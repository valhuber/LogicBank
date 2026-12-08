"""
Issue #40 (fixed in 1.34.11): when a client changes a parent attribute that child formulas read, the cascade
adjusts the parent's sum, and everything that depends on that sum must run: the parent's formulas and constraints,
and the grandparent's sums and counts. Before the fix the sum was right and the rest kept stale values, silently.
"""

import logging, sys, os
from decimal import Decimal

import sqlalchemy

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank
from logic_bank.util import ConstraintException

import examples.parent_cascade_rechain.db.models as models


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
session_maker = sqlalchemy.orm.sessionmaker()
session_maker.configure(bind=engine)
session = session_maker()

from examples.parent_cascade_rechain.logic.rules_bank import declare_logic
LogicBank.activate(session=session, activator=declare_logic)


def values():
    session.expire_all()
    order = session.get(models.Order, order_id)
    customer = session.get(models.Customer, customer_id)
    return order.total, order.with_tax, customer.balance, customer.big_order_count


print("\nSetup - an order of one item at 100, no discount")
customer = models.Customer()
session.add(customer)
session.commit()
customer_id = customer.id
order = models.Order(customer_id=customer_id, discount=Decimal(0))
session.add(order)
session.commit()
order_id = order.id
session.add(models.Item(order_id=order_id, price=Decimal(100)))
session.commit()
assert values() == (Decimal("100.00"), Decimal("200.00"), Decimal("100.00"), 1), f"setup: {values()}"

print("\nTest 1 - discount 20: the item and the sum change, and so do the parent formula, grandparent sum and count")
session.get(models.Order, order_id).discount = Decimal(20)
session.commit()
total, with_tax, balance, big_orders = values()
assert total == Decimal("80.00"), f"Order.total (the sum the cascade adjusts): {total}"
assert with_tax == Decimal("160.00"), f"Order.with_tax (parent formula on the sum) kept a stale value: {with_tax}"
assert balance == Decimal("80.00"), f"Customer.balance (grandparent sum) not adjusted: {balance}"
assert big_orders == 0, f"Customer.big_order_count (grandparent count, where total >= 90) not adjusted: {big_orders}"

print("\nTest 2 - discount 50: the total would be 50, so the parent constraint rejects the change")
session.get(models.Order, order_id).discount = Decimal(50)
try:
    session.commit()
    rejected = False
except ConstraintException as ce:
    session.rollback()
    assert "minimum total is 80" in str(ce), f"wrong message: {ce}"
    rejected = True
assert rejected, f"constraint on the adjusted sum was not checked: {values()}"
assert values() == (Decimal("80.00"), Decimal("160.00"), Decimal("80.00"), 0), f"after rollback: {values()}"

print("\nTest 3 - discount back to 0: everything returns to the original values")
session.get(models.Order, order_id).discount = Decimal(0)
session.commit()
assert values() == (Decimal("100.00"), Decimal("200.00"), Decimal("100.00"), 1), f"after reset: {values()}"

print("\ntest_parent_cascade_rechain: all tests passed\n")
