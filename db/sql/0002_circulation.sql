-- Срез участника 2: обслуживание читателей. Выполняется миграцией 0002.
-- Все изменения, затрагивающие экземпляры и очередь брони одной книги, сериализуются
-- блокировкой строки books. Единый порядок блокировок: readers -> books -> copy/loan/reservation.

-- 1. Изменение схемы с сохранением данных ------------------------------------
ALTER TABLE loans ADD COLUMN renewed_count smallint NOT NULL DEFAULT 0;
ALTER TABLE loans ADD CONSTRAINT loans_renewed_count_chk CHECK (renewed_count BETWEEN 0 AND 2);
ALTER TABLE readers ADD COLUMN block_reason text;
UPDATE readers SET block_reason = 'Причина не указана (заполнено при миграции)' WHERE status = 'blocked';

CREATE INDEX loans_reader_active_idx ON loans (reader_id) WHERE status = 'active';
CREATE INDEX reservations_queue_idx ON reservations (book_id, created_at) WHERE status = 'waiting';
CREATE INDEX fines_reader_unpaid_idx ON fines (reader_id) WHERE status = 'unpaid';

-- 2. Триггеры ----------------------------------------------------------------
-- Автор изменения берётся из параметра транзакции app.user_id (его выставляет API).
-- app.skip_audit действует только для владельца таблицы (массовая генерация данных).
CREATE FUNCTION lib_audit_row() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_old jsonb;
    v_new jsonb;
BEGIN
    IF current_setting('app.skip_audit', true) = 'on'
       AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'MEMBER') THEN
        RETURN NULL;
    END IF;
    IF TG_OP <> 'INSERT' THEN v_old := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN v_new := to_jsonb(NEW); END IF;
    IF TG_OP = 'UPDATE' AND v_old = v_new THEN
        RETURN NULL;
    END IF;
    INSERT INTO audit_log (entity_name, entity_id, operation, db_user, app_user_id, old_data, new_data)
    VALUES (TG_TABLE_NAME, (COALESCE(v_new, v_old) ->> TG_ARGV[0])::bigint, TG_OP, session_user,
            NULLIF(current_setting('app.user_id', true), '')::bigint, v_old, v_new);
    RETURN NULL;
END $$;

CREATE TRIGGER books_audit AFTER INSERT OR UPDATE OR DELETE ON books
    FOR EACH ROW EXECUTE FUNCTION lib_audit_row('book_id');
CREATE TRIGGER book_copies_audit AFTER INSERT OR UPDATE OR DELETE ON book_copies
    FOR EACH ROW EXECUTE FUNCTION lib_audit_row('copy_id');
CREATE TRIGGER readers_audit AFTER INSERT OR UPDATE OR DELETE ON readers
    FOR EACH ROW EXECUTE FUNCTION lib_audit_row('reader_id');
CREATE TRIGGER loans_audit AFTER INSERT OR UPDATE OR DELETE ON loans
    FOR EACH ROW EXECUTE FUNCTION lib_audit_row('loan_id');
CREATE TRIGGER reservations_audit AFTER INSERT OR UPDATE OR DELETE ON reservations
    FOR EACH ROW EXECUTE FUNCTION lib_audit_row('reservation_id');
CREATE TRIGGER fines_audit AFTER INSERT OR UPDATE OR DELETE ON fines
    FOR EACH ROW EXECUTE FUNCTION lib_audit_row('fine_id');

CREATE FUNCTION lib_touch_updated_at() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;

CREATE TRIGGER readers_touch BEFORE UPDATE ON readers FOR EACH ROW EXECUTE FUNCTION lib_touch_updated_at();
CREATE TRIGGER loans_touch BEFORE UPDATE ON loans FOR EACH ROW EXECUTE FUNCTION lib_touch_updated_at();
CREATE TRIGGER reservations_touch BEFORE UPDATE ON reservations
    FOR EACH ROW EXECUTE FUNCTION lib_touch_updated_at();
CREATE TRIGGER fines_touch BEFORE UPDATE ON fines FOR EACH ROW EXECUTE FUNCTION lib_touch_updated_at();

-- 3. Внутренние функции (роли приложения не выдаются) ------------------------
CREATE FUNCTION lib_lock_book(p_book_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    PERFORM 1 FROM books WHERE book_id = p_book_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Книга % не найдена', p_book_id USING ERRCODE = 'P0002';
    END IF;
END $$;

-- Освободившийся экземпляр: первому активному читателю очереди (на 3 дня) либо в фонд.
CREATE FUNCTION lib_release_copy(p_copy_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_res_id bigint;
    v_now timestamptz := clock_timestamp();
BEGIN
    SELECT r.reservation_id INTO v_res_id
      FROM reservations r
      JOIN readers rd ON rd.reader_id = r.reader_id
     WHERE r.book_id = (SELECT book_id FROM book_copies WHERE copy_id = p_copy_id)
       AND r.status = 'waiting' AND rd.status = 'active'
     ORDER BY r.created_at, r.reservation_id
     LIMIT 1
       FOR UPDATE OF r;

    IF v_res_id IS NULL THEN
        UPDATE book_copies SET status = 'available', updated_at = now() WHERE copy_id = p_copy_id;
    ELSE
        UPDATE book_copies SET status = 'reserved', updated_at = now() WHERE copy_id = p_copy_id;
        UPDATE reservations
           SET status = 'ready', ready_copy_id = p_copy_id, ready_at = v_now,
               expires_at = v_now + interval '3 days'
         WHERE reservation_id = v_res_id;
    END IF;
END $$;

-- Закрывает активную бронь (cancelled/expired). Вызывается под блокировкой книги.
CREATE FUNCTION lib_close_reservation(p_reservation_id bigint, p_status text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_res reservations%ROWTYPE;
BEGIN
    SELECT * INTO v_res FROM reservations WHERE reservation_id = p_reservation_id FOR UPDATE;
    IF NOT FOUND OR v_res.status NOT IN ('waiting', 'ready') THEN
        RETURN false;
    END IF;
    UPDATE reservations
       SET status = p_status,
           closed_at = GREATEST(clock_timestamp(), v_res.created_at, v_res.ready_at)
     WHERE reservation_id = p_reservation_id;
    IF v_res.status = 'ready' THEN
        PERFORM 1 FROM book_copies WHERE copy_id = v_res.ready_copy_id AND status = 'reserved';
        IF FOUND THEN
            PERFORM lib_release_copy(v_res.ready_copy_id);
        END IF;
    END IF;
    RETURN true;
END $$;

CREATE FUNCTION lib_expire_for_book(p_book_id bigint) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_id bigint;
    v_count integer := 0;
BEGIN
    FOR v_id IN
        SELECT reservation_id FROM reservations
         WHERE book_id = p_book_id AND status = 'ready' AND expires_at < clock_timestamp()
         ORDER BY reservation_id
    LOOP
        IF lib_close_reservation(v_id, 'expired') THEN
            v_count := v_count + 1;
        END IF;
    END LOOP;
    RETURN v_count;
END $$;

-- Штраф за просрочку: число календарных дней (UTC) после due_at * daily_fine.
-- Возврат в день окончания срока, даже позже часа due_at, не штрафуется.
CREATE FUNCTION lib_assess_overdue(p_loan_id bigint, p_at timestamptz) RETURNS numeric
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_reader_id bigint;
    v_days integer;
    v_rate numeric(10, 2);
BEGIN
    SELECT l.reader_id, (p_at AT TIME ZONE 'UTC')::date - (l.due_at AT TIME ZONE 'UTC')::date, rc.daily_fine
      INTO v_reader_id, v_days, v_rate
      FROM loans l
      JOIN readers r ON r.reader_id = l.reader_id
      JOIN reader_categories rc ON rc.reader_category_id = r.reader_category_id
     WHERE l.loan_id = p_loan_id;
    IF v_days <= 0 OR v_rate = 0 THEN
        RETURN 0;
    END IF;
    INSERT INTO fines (reader_id, loan_id, fine_type, amount, reason, assessed_at)
    VALUES (v_reader_id, p_loan_id, 'overdue', v_days * v_rate,
            format('Просрочка возврата на %s дн. (ставка %s руб./день)', v_days, v_rate), p_at);
    RETURN v_days * v_rate;
END $$;

-- 4. Бизнес-функции ----------------------------------------------------------
CREATE FUNCTION issue_loan(p_copy_id bigint, p_reader_id bigint, p_employee_id bigint,
                           p_notes text DEFAULT NULL) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_reader readers%ROWTYPE;
    v_rules reader_categories%ROWTYPE;
    v_copy book_copies%ROWTYPE;
    v_res reservations%ROWTYPE;
    v_book_id bigint;
    v_loan_id bigint;
    v_ahead bigint;
    v_free bigint;
    v_now timestamptz;
BEGIN
    SELECT * INTO v_reader FROM readers WHERE reader_id = p_reader_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Читатель не найден' USING ERRCODE = 'P0002';
    END IF;
    IF v_reader.status <> 'active' THEN
        RAISE EXCEPTION 'Читатель неактивен' USING ERRCODE = 'LB002';
    END IF;

    SELECT book_id INTO v_book_id FROM book_copies WHERE copy_id = p_copy_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Экземпляр не найден' USING ERRCODE = 'P0002';
    END IF;
    PERFORM lib_lock_book(v_book_id);
    PERFORM lib_expire_for_book(v_book_id);
    SELECT * INTO v_copy FROM book_copies WHERE copy_id = p_copy_id FOR UPDATE;
    IF v_copy.status NOT IN ('available', 'reserved') THEN
        RAISE EXCEPTION 'Экземпляр недоступен' USING ERRCODE = 'LB001';
    END IF;

    v_now := clock_timestamp();
    SELECT * INTO v_rules FROM reader_categories WHERE reader_category_id = v_reader.reader_category_id;
    IF EXISTS (SELECT 1 FROM loans WHERE reader_id = p_reader_id AND status = 'active' AND due_at < v_now) THEN
        RAISE EXCEPTION 'Есть просроченные выдачи' USING ERRCODE = 'LB004';
    END IF;
    IF (SELECT count(*) FROM loans WHERE reader_id = p_reader_id AND status = 'active')
       >= v_rules.max_active_loans THEN
        RAISE EXCEPTION 'Превышен лимит выдач' USING ERRCODE = 'LB003';
    END IF;
    IF (SELECT COALESCE(sum(amount), 0) FROM fines WHERE reader_id = p_reader_id AND status = 'unpaid')
       > v_rules.max_unpaid_fine THEN
        RAISE EXCEPTION 'Превышен долг по штрафам' USING ERRCODE = 'LB005';
    END IF;

    SELECT * INTO v_res FROM reservations
     WHERE reader_id = p_reader_id AND book_id = v_book_id AND status IN ('waiting', 'ready')
       FOR UPDATE;

    IF v_copy.status = 'reserved' THEN
        IF v_res.status IS DISTINCT FROM 'ready' OR v_res.ready_copy_id IS DISTINCT FROM p_copy_id THEN
            RAISE EXCEPTION 'Экземпляр закреплён за другим читателем' USING ERRCODE = 'LB007';
        END IF;
    ELSIF v_res.status IS DISTINCT FROM 'ready' THEN
        -- Свободный экземпляр нельзя выдать в обход очереди.
        SELECT count(*) INTO v_ahead
          FROM reservations r
          JOIN readers rd ON rd.reader_id = r.reader_id AND rd.status = 'active'
         WHERE r.book_id = v_book_id AND r.status = 'waiting' AND r.reader_id <> p_reader_id
           AND (v_res.reservation_id IS NULL
                OR (r.created_at, r.reservation_id) < (v_res.created_at, v_res.reservation_id));
        SELECT count(*) INTO v_free FROM book_copies WHERE book_id = v_book_id AND status = 'available';
        IF v_ahead >= v_free THEN
            RAISE EXCEPTION 'Экземпляр ожидают читатели из очереди' USING ERRCODE = 'LB007';
        END IF;
    END IF;

    INSERT INTO loans (copy_id, reader_id, issued_by, issued_at, due_at, notes)
    VALUES (p_copy_id, p_reader_id, p_employee_id, v_now,
            v_now + make_interval(days => v_rules.loan_days), p_notes)
    RETURNING loan_id INTO v_loan_id;
    UPDATE book_copies SET status = 'loaned', updated_at = now() WHERE copy_id = p_copy_id;

    IF v_res.reservation_id IS NOT NULL THEN
        UPDATE reservations
           SET status = 'fulfilled', ready_copy_id = p_copy_id,
               ready_at = COALESCE(v_res.ready_at, v_now),
               expires_at = COALESCE(v_res.expires_at, v_now + interval '3 days'),
               closed_at = GREATEST(v_now, v_res.created_at, v_res.ready_at),
               fulfilled_loan_id = v_loan_id
         WHERE reservation_id = v_res.reservation_id;
        -- Читателю выдан другой экземпляр: закреплённый переходит дальше по очереди.
        IF v_res.status = 'ready' AND v_res.ready_copy_id <> p_copy_id THEN
            PERFORM lib_release_copy(v_res.ready_copy_id);
        END IF;
    END IF;
    RETURN v_loan_id;
END $$;

-- Возвращает сумму начисленных штрафов.
CREATE FUNCTION return_loan(p_loan_id bigint, p_employee_id bigint, p_condition text,
                            p_comment text DEFAULT NULL, p_damage_fine numeric DEFAULT NULL)
RETURNS numeric
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_loan loans%ROWTYPE;
    v_book_id bigint;
    v_total numeric(10, 2);
    v_now timestamptz;
BEGIN
    SELECT c.book_id INTO v_book_id
      FROM loans l JOIN book_copies c ON c.copy_id = l.copy_id
     WHERE l.loan_id = p_loan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Выдача не найдена' USING ERRCODE = 'P0002';
    END IF;
    PERFORM lib_lock_book(v_book_id);
    SELECT * INTO v_loan FROM loans WHERE loan_id = p_loan_id FOR UPDATE;
    IF v_loan.status <> 'active' THEN
        RAISE EXCEPTION 'Выдача уже закрыта' USING ERRCODE = 'LB008';
    END IF;

    v_now := clock_timestamp();
    INSERT INTO loan_returns (loan_id, returned_at, accepted_by, return_condition, comment)
    VALUES (p_loan_id, v_now, p_employee_id, p_condition, p_comment);
    UPDATE loans SET status = 'returned' WHERE loan_id = p_loan_id;
    v_total := lib_assess_overdue(p_loan_id, v_now);

    IF p_condition = 'damaged' THEN
        -- Повреждённый экземпляр списывается; сумму ущерба определяет библиотекарь.
        UPDATE book_copies SET copy_condition = 'damaged', status = 'written_off', updated_at = now()
         WHERE copy_id = v_loan.copy_id;
        IF p_damage_fine > 0 THEN
            INSERT INTO fines (reader_id, loan_id, fine_type, amount, reason, assessed_at)
            VALUES (v_loan.reader_id, p_loan_id, 'damage', p_damage_fine, 'Повреждение экземпляра', v_now);
            v_total := v_total + p_damage_fine;
        END IF;
    ELSE
        UPDATE book_copies SET copy_condition = p_condition, updated_at = now() WHERE copy_id = v_loan.copy_id;
        PERFORM lib_release_copy(v_loan.copy_id);
    END IF;
    RETURN v_total;
END $$;

CREATE FUNCTION mark_loan_lost(p_loan_id bigint) RETURNS numeric
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_loan loans%ROWTYPE;
    v_book_id bigint;
    v_price numeric(10, 2);
    v_total numeric(10, 2);
    v_now timestamptz;
BEGIN
    SELECT c.book_id INTO v_book_id
      FROM loans l JOIN book_copies c ON c.copy_id = l.copy_id
     WHERE l.loan_id = p_loan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Выдача не найдена' USING ERRCODE = 'P0002';
    END IF;
    PERFORM lib_lock_book(v_book_id);
    SELECT * INTO v_loan FROM loans WHERE loan_id = p_loan_id FOR UPDATE;
    IF v_loan.status <> 'active' THEN
        RAISE EXCEPTION 'Выдача уже закрыта' USING ERRCODE = 'LB008';
    END IF;

    v_now := clock_timestamp();
    UPDATE loans SET status = 'lost' WHERE loan_id = p_loan_id;
    UPDATE book_copies SET status = 'lost', updated_at = now()
     WHERE copy_id = v_loan.copy_id RETURNING replacement_price INTO v_price;
    v_total := lib_assess_overdue(p_loan_id, v_now);
    IF v_price > 0 THEN
        INSERT INTO fines (reader_id, loan_id, fine_type, amount, reason, assessed_at)
        VALUES (v_loan.reader_id, p_loan_id, 'loss', v_price, 'Утрата экземпляра', v_now);
        v_total := v_total + v_price;
    END IF;
    RETURN v_total;
END $$;

CREATE FUNCTION renew_loan(p_loan_id bigint) RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_loan loans%ROWTYPE;
    v_reader readers%ROWTYPE;
    v_book_id bigint;
    v_reader_id bigint;
    v_days smallint;
    v_due timestamptz;
BEGIN
    SELECT c.book_id, l.reader_id INTO v_book_id, v_reader_id
      FROM loans l JOIN book_copies c ON c.copy_id = l.copy_id
     WHERE l.loan_id = p_loan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Выдача не найдена' USING ERRCODE = 'P0002';
    END IF;
    SELECT * INTO v_reader FROM readers WHERE reader_id = v_reader_id FOR NO KEY UPDATE;
    PERFORM lib_lock_book(v_book_id);
    SELECT * INTO v_loan FROM loans WHERE loan_id = p_loan_id FOR UPDATE;
    IF v_loan.status <> 'active' THEN
        RAISE EXCEPTION 'Выдача уже закрыта' USING ERRCODE = 'LB008';
    END IF;
    IF v_reader.status <> 'active' THEN
        RAISE EXCEPTION 'Читатель неактивен' USING ERRCODE = 'LB002';
    END IF;
    IF v_loan.due_at < clock_timestamp() THEN
        RAISE EXCEPTION 'Выдача просрочена' USING ERRCODE = 'LB004';
    END IF;
    IF v_loan.renewed_count >= 2
       OR EXISTS (SELECT 1 FROM reservations WHERE book_id = v_book_id AND status = 'waiting') THEN
        RAISE EXCEPTION 'Продление недоступно' USING ERRCODE = 'LB010';
    END IF;
    SELECT loan_days INTO v_days FROM reader_categories
     WHERE reader_category_id = v_reader.reader_category_id;
    UPDATE loans SET due_at = due_at + make_interval(days => v_days), renewed_count = renewed_count + 1
     WHERE loan_id = p_loan_id RETURNING due_at INTO v_due;
    RETURN v_due;
END $$;

CREATE FUNCTION reserve_book(p_reader_id bigint, p_book_id bigint) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_status text;
    v_max_fine numeric(10, 2);
    v_res_id bigint;
    v_copy_id bigint;
BEGIN
    SELECT r.status, rc.max_unpaid_fine INTO v_status, v_max_fine
      FROM readers r JOIN reader_categories rc ON rc.reader_category_id = r.reader_category_id
     WHERE r.reader_id = p_reader_id
       FOR NO KEY UPDATE OF r;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Читатель не найден' USING ERRCODE = 'P0002';
    END IF;
    IF v_status <> 'active' THEN
        RAISE EXCEPTION 'Читатель неактивен' USING ERRCODE = 'LB002';
    END IF;
    PERFORM lib_lock_book(p_book_id);
    PERFORM lib_expire_for_book(p_book_id);
    IF (SELECT COALESCE(sum(amount), 0) FROM fines WHERE reader_id = p_reader_id AND status = 'unpaid')
       > v_max_fine THEN
        RAISE EXCEPTION 'Превышен долг по штрафам' USING ERRCODE = 'LB005';
    END IF;
    IF EXISTS (SELECT 1 FROM reservations
                WHERE reader_id = p_reader_id AND book_id = p_book_id AND status IN ('waiting', 'ready'))
       OR EXISTS (SELECT 1 FROM loans l JOIN book_copies c ON c.copy_id = l.copy_id
                   WHERE l.reader_id = p_reader_id AND c.book_id = p_book_id AND l.status = 'active')
       OR NOT EXISTS (SELECT 1 FROM book_copies
                       WHERE book_id = p_book_id AND status NOT IN ('written_off', 'lost')) THEN
        RAISE EXCEPTION 'Бронирование недоступно' USING ERRCODE = 'LB006';
    END IF;

    INSERT INTO reservations (reader_id, book_id, created_at)
    VALUES (p_reader_id, p_book_id, clock_timestamp())
    RETURNING reservation_id INTO v_res_id;
    SELECT copy_id INTO v_copy_id FROM book_copies
     WHERE book_id = p_book_id AND status = 'available' ORDER BY copy_id LIMIT 1 FOR UPDATE;
    IF FOUND THEN
        PERFORM lib_release_copy(v_copy_id);
    END IF;
    RETURN v_res_id;
END $$;

CREATE FUNCTION cancel_reservation(p_reservation_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_book_id bigint;
BEGIN
    SELECT book_id INTO v_book_id FROM reservations WHERE reservation_id = p_reservation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь не найдена' USING ERRCODE = 'P0002';
    END IF;
    PERFORM lib_lock_book(v_book_id);
    IF NOT lib_close_reservation(p_reservation_id, 'cancelled') THEN
        RAISE EXCEPTION 'Бронь уже закрыта' USING ERRCODE = 'LB009';
    END IF;
END $$;

-- Закрепляет свободный экземпляр за первой бронью очереди (например, после поступления).
CREATE FUNCTION mark_reservation_ready(p_reservation_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_book_id bigint;
    v_copy_id bigint;
    v_first bigint;
BEGIN
    SELECT book_id INTO v_book_id FROM reservations WHERE reservation_id = p_reservation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь не найдена' USING ERRCODE = 'P0002';
    END IF;
    PERFORM lib_lock_book(v_book_id);
    PERFORM 1 FROM reservations WHERE reservation_id = p_reservation_id AND status = 'waiting';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь не в статусе ожидания' USING ERRCODE = 'LB009';
    END IF;
    SELECT r.reservation_id INTO v_first
      FROM reservations r JOIN readers rd ON rd.reader_id = r.reader_id AND rd.status = 'active'
     WHERE r.book_id = v_book_id AND r.status = 'waiting'
     ORDER BY r.created_at, r.reservation_id LIMIT 1;
    IF v_first IS DISTINCT FROM p_reservation_id THEN
        RAISE EXCEPTION 'Бронь не первая в очереди' USING ERRCODE = 'LB006';
    END IF;
    SELECT copy_id INTO v_copy_id FROM book_copies
     WHERE book_id = v_book_id AND status = 'available' ORDER BY copy_id LIMIT 1 FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Нет свободного экземпляра' USING ERRCODE = 'LB001';
    END IF;
    PERFORM lib_release_copy(v_copy_id);
END $$;

CREATE FUNCTION expire_reservations() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_book_id bigint;
    v_count integer := 0;
BEGIN
    -- Книги блокируются по возрастанию ID, чтобы не было взаимных блокировок.
    FOR v_book_id IN
        SELECT DISTINCT book_id FROM reservations
         WHERE status = 'ready' AND expires_at < clock_timestamp()
         ORDER BY book_id
    LOOP
        PERFORM lib_lock_book(v_book_id);
        v_count := v_count + lib_expire_for_book(v_book_id);
    END LOOP;
    RETURN v_count;
END $$;

CREATE FUNCTION write_off_copy(p_copy_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_book_id bigint;
    v_status text;
    v_other bigint;
BEGIN
    SELECT book_id INTO v_book_id FROM book_copies WHERE copy_id = p_copy_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Экземпляр не найден' USING ERRCODE = 'P0002';
    END IF;
    PERFORM lib_lock_book(v_book_id);
    SELECT status INTO v_status FROM book_copies WHERE copy_id = p_copy_id FOR UPDATE;
    IF v_status NOT IN ('available', 'reserved') THEN
        RAISE EXCEPTION 'Экземпляр нельзя списать' USING ERRCODE = 'LB001';
    END IF;
    UPDATE book_copies SET status = 'written_off', updated_at = now() WHERE copy_id = p_copy_id;
    -- Бронь на этот экземпляр возвращается в очередь и при возможности получает другой.
    UPDATE reservations SET status = 'waiting', ready_copy_id = NULL, ready_at = NULL, expires_at = NULL
     WHERE ready_copy_id = p_copy_id AND status = 'ready';
    IF FOUND THEN
        SELECT copy_id INTO v_other FROM book_copies
         WHERE book_id = v_book_id AND status = 'available' ORDER BY copy_id LIMIT 1 FOR UPDATE;
        IF FOUND THEN
            PERFORM lib_release_copy(v_other);
        END IF;
    END IF;
END $$;

CREATE FUNCTION lib_close_fine(p_fine_id bigint, p_employee_id bigint, p_status text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_fine fines%ROWTYPE;
BEGIN
    SELECT * INTO v_fine FROM fines WHERE fine_id = p_fine_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Штраф не найден' USING ERRCODE = 'P0002';
    END IF;
    IF v_fine.status <> 'unpaid' THEN
        RAISE EXCEPTION 'Штраф уже закрыт' USING ERRCODE = 'LB012';
    END IF;
    UPDATE fines SET status = p_status, processed_by = p_employee_id,
                     closed_at = GREATEST(clock_timestamp(), v_fine.assessed_at)
     WHERE fine_id = p_fine_id;
END $$;

CREATE FUNCTION pay_fine(p_fine_id bigint, p_employee_id bigint) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT lib_close_fine(p_fine_id, p_employee_id, 'paid');
$$;

CREATE FUNCTION waive_fine(p_fine_id bigint, p_employee_id bigint) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT lib_close_fine(p_fine_id, p_employee_id, 'waived');
$$;

CREATE FUNCTION archive_reader(p_reader_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_res record;
BEGIN
    PERFORM 1 FROM readers WHERE reader_id = p_reader_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Читатель не найден' USING ERRCODE = 'P0002';
    END IF;
    IF EXISTS (SELECT 1 FROM loans WHERE reader_id = p_reader_id AND status = 'active')
       OR EXISTS (SELECT 1 FROM fines WHERE reader_id = p_reader_id AND status = 'unpaid') THEN
        RAISE EXCEPTION 'У читателя есть книги или долги' USING ERRCODE = 'LB011';
    END IF;
    UPDATE readers SET status = 'archived' WHERE reader_id = p_reader_id;
    FOR v_res IN
        SELECT reservation_id, book_id FROM reservations
         WHERE reader_id = p_reader_id AND status IN ('waiting', 'ready') ORDER BY book_id
    LOOP
        PERFORM lib_lock_book(v_res.book_id);
        PERFORM lib_close_reservation(v_res.reservation_id, 'cancelled');
    END LOOP;
END $$;
