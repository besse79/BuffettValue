"""Close a cash-only day. Never value an open position at zero."""
from datetime import datetime, timezone
import os
import psycopg
from buffettvalue.paper_portfolio import PostgresPaperLedger
from buffettvalue.paper_cycle import PAPER_ACCOUNT_ID


def close(db, now):
    if db.info.dbname != 'buffettvalue_paper':
        raise ValueError('unexpected ledger')
    ledger = PostgresPaperLedger(db)
    status = ledger.read_status(PAPER_ACCOUNT_ID)
    if status['status'] != 'AVAILABLE':
        raise ValueError('existing account required')
    if not status['positions']:
        return ledger.mark_to_market(account_id=PAPER_ACCOUNT_ID,
                                     valuation_date=now.date().isoformat(),
                                     valuation_at=now.isoformat(), marks=[])
    if (status['last_valuation'] or {}).get('date') != now.date().isoformat():
        raise ValueError('open positions require a fresh runner valuation')


if __name__ == '__main__':
    with psycopg.connect(os.environ['BUFFETTVALUE_PAPER_LEDGER_DSN']) as db:
        close(db, datetime.now(timezone.utc))
