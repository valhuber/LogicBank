"""
A caller cannot alter a sum, count or formula column: on an update, the value sent is ignored (logged, no error), as it
already was on an insert. Was: the value was stored, and later adjustments built on it. 1.36.04.

Still open to callers: a formula that reads its own column, a formula with a when_condition (between its edges, the
column belongs to others), and Rule.copy (eg, edit the address copied from the customer).
"""
import unittest

from sqlalchemy import Column, ForeignKey, Integer, String, create_engine, text
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from logic_bank.logic_bank import LogicBank, Rule
from logic_bank.util import ConstraintException

Base = declarative_base()


class Customer(Base):
    __tablename__ = "customer"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    credit_limit = Column(Integer)
    balance = Column(Integer)
    order_count = Column(Integer)
    available = Column(Integer)
    language = Column(String)
    status = Column(String)
    discount = Column(Integer)
    created_by = Column(String)
    OrderList = relationship("Order", back_populates="customer")


class Order(Base):
    __tablename__ = "order"
    id = Column(Integer, primary_key=True)
    customer_id = Column(ForeignKey("customer.id"))
    quantity = Column(Integer)
    price = Column(Integer)
    amount = Column(Integer)
    customer_name = Column(String)
    discount = Column(Integer)
    note = Column(String)
    customer = relationship("Customer", back_populates="OrderList")


def created_by(row, old_row, logic_row):
    return "system"


def keep_if_set(row, old_row, logic_row):
    return getattr(row, "note") or "none"


def declare_logic():
    Rule.sum(derive=Customer.balance, as_sum_of=Order.amount)
    Rule.count(derive=Customer.order_count, as_count_of=Order)
    Rule.formula(derive=Customer.available, as_expression=lambda row: row.credit_limit - (row.balance or 0))
    Rule.formula(derive=Customer.language, as_expression=lambda row: row.language or "en")
    Rule.formula(derive=Customer.status, as_expression=lambda row: "over", when_condition=lambda row: (row.balance or 0) > 50)
    Rule.formula(derive=Customer.created_by, calling=created_by)
    Rule.constraint(validate=Customer, as_condition=lambda row: (row.balance or 0) <= row.credit_limit, error_msg="over limit")
    Rule.formula(derive=Order.amount, as_expression=lambda row: row.quantity * row.price)
    Rule.formula(derive=Order.discount, as_expression=lambda row: row.customer.discount)
    Rule.formula(derive=Order.note, calling=keep_if_set)
    Rule.copy(derive=Order.customer_name, from_parent=Customer.name)


class Test(unittest.TestCase):

    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)()
        LogicBank.activate(session=self.session, activator=declare_logic)
        self.session.add(Customer(id=1, name="Alice", credit_limit=100))
        self.session.add(Customer(id=2, name="Bob", credit_limit=100))
        self.session.commit()
        self.session.add(Order(id=1, customer_id=1, quantity=2, price=10))
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def set(self, a_class, id, **values):
        row = self.session.get(a_class, id)
        for name, value in values.items():
            setattr(row, name, value)
        self.session.commit()

    def check(self, a_class, id, **values):
        self.session.expire_all()
        row = self.session.get(a_class, id)
        self.assertEqual(values, {name: getattr(row, name) for name in values})

    def test_sum_count_formula_ignored(self):
        self.set(Customer, 1, balance=0, order_count=99, available=1000, created_by="me")
        self.check(Customer, 1, balance=20, order_count=1, available=80, created_by="system")
        self.set(Order, 1, amount=1)
        self.check(Order, 1, amount=20)
        self.check(Customer, 1, balance=20)

    def test_formula_on_a_parent_column_of_the_same_name(self):
        """ row.customer.discount is the parent's column: the formula does not read its own """
        self.set(Customer, 1, discount=5)
        self.check(Order, 1, discount=5)
        self.set(Order, 1, discount=90)
        self.check(Order, 1, discount=5)

    def test_other_changes_in_the_same_update_kept(self):
        self.set(Customer, 1, balance=0, name="Alicia", credit_limit=200)
        self.check(Customer, 1, balance=20, name="Alicia", credit_limit=200, available=180)

    def test_cannot_dodge_a_constraint(self):
        """ balance lowered so a big order fits, in the same transaction and in an earlier one """
        self.set(Customer, 1, balance=0)
        with self.assertRaises(ConstraintException):
            self.set(Order, 1, quantity=11)
        self.session.rollback()
        self.session.get(Customer, 1).balance = 0
        with self.assertRaises(ConstraintException):
            self.set(Order, 1, quantity=11)
        self.session.rollback()
        self.check(Customer, 1, balance=20)

    def test_adjusted_in_the_same_transaction(self):
        """ either order of change: the caller's value is dropped, the child's adjustment is kept """
        for parent_first in (True, False):
            with self.subTest(parent_first=parent_first):
                order, customer = self.session.get(Order, 1), self.session.get(Customer, 1)
                quantity = order.quantity + 1
                if parent_first:
                    customer.balance = 5
                    order.quantity = quantity
                else:
                    order.quantity = quantity
                    customer.balance = 5
                self.session.commit()
                self.check(Customer, 1, balance=quantity * 10, order_count=1, available=100 - quantity * 10)

    def test_new_child_and_reparent(self):
        customer = self.session.get(Customer, 1)
        customer.balance = 7
        self.session.add(Order(id=2, customer_id=1, quantity=1, price=5))
        self.session.commit()
        self.check(Customer, 1, balance=25, order_count=2)
        self.session.get(Customer, 2).order_count = 50
        self.session.get(Customer, 1).order_count = 50
        self.set(Order, 2, customer_id=2)
        self.check(Customer, 1, balance=20, order_count=1)
        self.check(Customer, 2, balance=5, order_count=1)

    def test_set_without_reading_first(self):
        """ an expired row: SQLAlchemy does not know the old value, so it is read from the database """
        customer = self.session.get(Customer, 1)
        self.session.commit()                       # expires customer
        customer.balance = 0
        self.session.commit()
        self.check(Customer, 1, balance=20)

    def test_null_stored_value(self):
        self.session.execute(text("update customer set balance = null where id = 2"))
        self.session.commit()
        self.set(Customer, 2, balance=30)
        self.check(Customer, 2, balance=None)

    def test_insert_ignored(self):
        self.session.add(Customer(id=3, name="C", credit_limit=100, balance=50, order_count=5, available=1))
        self.session.commit()
        self.check(Customer, 3, balance=0, order_count=0, available=100)

    def test_still_open_to_callers(self):
        self.set(Customer, 1, language="fr", status="vip")
        self.check(Customer, 1, language="fr", status="vip")
        self.set(Order, 1, customer_name="Alice Smith", note="gift")
        self.check(Order, 1, customer_name="Alice Smith", note="gift")
        self.set(Customer, 1, language=None)
        self.check(Customer, 1, language="en")


if __name__ == "__main__":
    unittest.main()
