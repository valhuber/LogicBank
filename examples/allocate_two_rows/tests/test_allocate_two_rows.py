"""
Allocate with a two-row allocation (1.34.10): the allocation row (PaymentLine) has no relationship to the recipient
(Installment); the allocator receives the installment and inserts the LineDetail that points to it.
"""

import logging, sys, os
from decimal import Decimal

import sqlalchemy
from sqlalchemy import text

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank

import examples.allocate_two_rows.db.models as models


def setup_logging():
    logic_logger = logging.getLogger('logic_logger')
    logic_logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter('%(message)s - %(asctime)s - %(name)s - %(levelname)s'))
    logic_logger.addHandler(handler)


setup_logging()
basedir = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))
db_file = os.path.join(basedir, "db/database.db")
if os.path.exists(db_file):
    os.remove(db_file)
engine = sqlalchemy.create_engine("sqlite:///" + db_file, echo=False)
models.metadata.create_all(engine)
with engine.begin() as conn:
    conn.execute(text("INSERT INTO Customer (id, name) VALUES (1, 'ACME')"))
    conn.execute(text("INSERT INTO Installment (id, customer_id, due, amount, paid_amount) VALUES "
                      "(1, 1, '2026-10-01', 60, 0), (2, 1, '2026-11-01', 70, 0), (3, 1, '2026-12-01', 50, 0)"))
session_maker = sqlalchemy.orm.sessionmaker()
session_maker.configure(bind=engine)
session = session_maker()

from examples.allocate_two_rows.logic.rules_bank import declare_logic
LogicBank.activate(session=session, activator=declare_logic)


def installment(id) -> models.Installment:
    return session.get(models.Installment, id)


print("\nTest 1 - a payment of 100 pays the oldest installment (60) and 40 of the next (70)")
session.add(models.Payment(customer_id=1, amount=100))
session.commit()
payment = session.query(models.Payment).one()
lines = sorted(payment.PaymentLineList, key=lambda line: line.id)
assert len(lines) == 2, f"expected 2 payment lines, got {len(lines)}"
assert [len(line.LineDetailList) for line in lines] == [1, 1], "each line should have one detail"
assert [line.LineDetailList[0].installment_id for line in lines] == [1, 2], "not oldest first"
assert [line.amount for line in lines] == [Decimal(60), Decimal(40)], f"line amounts {[l.amount for l in lines]}"
assert payment.allocated_amount == Decimal(100), f"payment allocated {payment.allocated_amount}"
assert installment(1).paid_amount == Decimal(60) and installment(2).paid_amount == Decimal(40), "installments not paid"
assert installment(3).paid_amount == Decimal(0), "third installment should be untouched"

print("\nTest 2 - a second payment of 50 continues with the 30 left on installment 2, then 20 of installment 3")
session.add(models.Payment(customer_id=1, amount=50))
session.commit()
assert installment(2).paid_amount == Decimal(70), f"installment 2 paid {installment(2).paid_amount}"
assert installment(3).paid_amount == Decimal(20), f"installment 3 paid {installment(3).paid_amount}"

print("\nTest 3 - the allocator declines an installment (due after pay_through): no empty payment line is saved")
session.add(models.Payment(customer_id=1, amount=500, pay_through="2026-11-15"))
session.commit()
third = session.query(models.Payment).order_by(models.Payment.id.desc()).first()
assert len(third.PaymentLineList) == 0, f"expected no lines (installment 3 is due 2026-12-01), got {len(third.PaymentLineList)}"
assert session.query(models.PaymentLine).count() == 4, f"payment lines: {session.query(models.PaymentLine).count()}"
assert installment(3).paid_amount == Decimal(20), "installment 3 changed"

print("\ntest_allocate_two_rows: all tests passed\n")
