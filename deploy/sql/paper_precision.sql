-- Run on the backed-up BuffettValue ledger only, outside a daily cycle.
-- Widen the original schema without rescaling any historical amounts.
BEGIN;
SET LOCAL lock_timeout = '2s';
DO $$
DECLARE
    spec record;
    current_type text;
BEGIN
    FOR spec IN SELECT * FROM (VALUES
        ('bv_paper_account','cash','numeric(18,2)','numeric(24,8)'),
        ('bv_paper_position','quantity','bigint','numeric(25,6)'),
        ('bv_paper_trade','quantity','bigint','numeric(25,6)'),
        ('bv_paper_valuation','cash_eur','numeric(18,2)','numeric(24,8)'),
        ('bv_paper_valuation','equity_eur','numeric(18,2)','numeric(24,8)')
    ) AS settings(tbl,col,source_type,target_type)
    LOOP
        SELECT format_type(atttypid, atttypmod) INTO STRICT current_type
          FROM pg_attribute WHERE attrelid=spec.tbl::regclass
           AND attname=spec.col AND NOT attisdropped;
        IF current_type = spec.source_type THEN
            EXECUTE format('ALTER TABLE %I ALTER COLUMN %I TYPE %s',
                           spec.tbl, spec.col, spec.target_type);
        ELSIF current_type <> spec.target_type THEN
            RAISE EXCEPTION 'Unexpected type on %.%', spec.tbl, spec.col;
        END IF;
    END LOOP;
END $$;
COMMIT;
