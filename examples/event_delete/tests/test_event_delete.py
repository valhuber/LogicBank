"""
logic_row.delete(row=) in an event: runs the row's delete logic (parent sums and counts, cascade) and deletes it.
Was: ran INSERT logic (counts went up) and never deleted the row. 1.36.04.

Customer.item_count <- Order.item_count <- Item; Product.sold_count <- Item (an Item has two parents).
An event on Order deletes rows of that Order, as its notes say, in row logic or in commit logic.
"""
import unittest

import sqlalchemy
from sqlalchemy import Column, ForeignKey, Integer, String
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from logic_bank.logic_bank import LogicBank, Rule

Base = declarative_base()


class Customer(Base):
    __tablename__ = "customer"
    id = Column(Integer, primary_key=True)
    order_count = Column(Integer, server_default="0")
    item_count = Column(Integer, server_default="0")
    OrderList = relationship("Order", back_populates="customer")


class Product(Base):
    __tablename__ = "product"
    id = Column(Integer, primary_key=True)
    sold_count = Column(Integer, server_default="0")
    note_count = Column(Integer, server_default="0")
    ItemList = relationship("Item", back_populates="product")
    NoteList = relationship("Note", back_populates="product")


class Order(Base):
    __tablename__ = "order"
    id = Column(Integer, primary_key=True)
    customer_id = Column(ForeignKey("customer.id"))
    notes = Column(String)
    replaces_id = Column(Integer)
    item_count = Column(Integer, server_default="0")
    customer = relationship("Customer", back_populates="OrderList")
    ItemList = relationship("Item", back_populates="order", cascade="all, delete-orphan")
    NoteList = relationship("Note", back_populates="order", cascade="all, delete", passive_deletes=True)


class Item(Base):
    __tablename__ = "item"
    id = Column(Integer, primary_key=True)
    order_id = Column(ForeignKey("order.id"))
    product_id = Column(ForeignKey("product.id"))
    order = relationship("Order", back_populates="ItemList")
    product = relationship("Product", back_populates="ItemList")


class Note(Base):
    """ like Item, with passive_deletes: LogicBank, not SQLAlchemy, cascades the delete """
    __tablename__ = "note"
    id = Column(Integer, primary_key=True)
    order_id = Column(ForeignKey("order.id", ondelete="CASCADE"))
    product_id = Column(ForeignKey("product.id"))
    order = relationship("Order", back_populates="NoteList")
    product = relationship("Product", back_populates="NoteList")


def delete_requested(row, old_row, logic_row):
    """ Order event: notes "drop item" deletes the order's first Item; "replace" deletes the order it replaces """
    if row.notes.endswith("drop item"):
        logic_row.delete(reason="event", row=row.ItemList[0])
    if row.notes.endswith("replace"):
        logic_row.delete(reason="event", row=logic_row.session.get(Order, row.replaces_id))


def declare_logic():
    Rule.count(derive=Order.item_count, as_count_of=Item)
    Rule.sum(derive=Customer.item_count, as_sum_of=Order.item_count)
    Rule.count(derive=Customer.order_count, as_count_of=Order)
    Rule.count(derive=Product.sold_count, as_count_of=Item)
    Rule.count(derive=Product.note_count, as_count_of=Note)
    Rule.row_event(on_class=Order, calling=delete_requested,
                   when_condition=lambda row: (row.notes or "").startswith("row:"))
    Rule.commit_row_event(on_class=Order, calling=delete_requested,
                          when_condition=lambda row: (row.notes or "").startswith("commit:"))


class Test(unittest.TestCase):

    def setUp(self):
        self.engine = sqlalchemy.create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        LogicBank.activate(session=self.session, activator=declare_logic, aggregate_defaults=True)
        self.session.add_all([Customer(id=1), Product(id=1)])
        self.session.commit()
        for order_id in (1, 2):
            order = Order(id=order_id, customer_id=1)
            order.ItemList = [Item(product_id=1), Item(product_id=1)]
            order.NoteList = [Note(product_id=1)]
            self.session.add(order)
            self.session.commit()
        self.check(orders=2, items=4)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def check(self, orders, items):
        self.session.expire_all()
        customer, product = self.session.get(Customer, 1), self.session.get(Product, 1)
        assert self.session.query(Order).count() == orders, f"orders: {self.session.query(Order).count()}"
        assert self.session.query(Item).count() == items, f"items: {self.session.query(Item).count()}"
        assert customer.order_count == orders, f"Customer.order_count: {customer.order_count}, not {orders}"
        assert customer.item_count == items, f"Customer.item_count: {customer.item_count}, not {items}"
        assert product.sold_count == items, f"Product.sold_count: {product.sold_count}, not {items}"
        assert self.session.query(Note).count() == orders, f"notes: {self.session.query(Note).count()}"
        assert product.note_count == orders, f"Product.note_count: {product.note_count}, not {orders}"
        for order in self.session.query(Order):
            assert order.item_count == len(order.ItemList), f"Order {order.id}.item_count: {order.item_count}"

    def test_row_event_deletes_child(self):
        self.session.get(Order, 1).notes = "row: drop item"
        self.session.commit()
        self.check(orders=2, items=3)

    def test_commit_event_deletes_child(self):
        self.session.get(Order, 1).notes = "commit: drop item"
        self.session.commit()
        self.check(orders=2, items=3)

    def test_row_event_deletes_order_and_its_items(self):
        order = self.session.get(Order, 2)
        order.replaces_id, order.notes = 1, "row: replace"
        self.session.commit()
        self.check(orders=1, items=2)

    def test_commit_event_deletes_order_and_its_items(self):
        order = self.session.get(Order, 2)
        order.replaces_id, order.notes = 1, "commit: replace"
        self.session.commit()
        self.check(orders=1, items=2)

    def test_client_delete_is_unchanged(self):
        self.session.delete(self.session.get(Order, 1))
        self.session.commit()
        self.check(orders=1, items=2)

    def test_client_delete_with_passive_deletes_children_loaded(self):
        """ loaded, so SQLAlchemy queues the Notes too: was adjusted twice (Product.note_count 0, not 1) """
        order = self.session.get(Order, 1)
        assert len(order.NoteList) == 1
        self.session.delete(order)
        self.session.commit()
        self.check(orders=1, items=2)

    def test_client_deletes_child_then_parent(self):
        """ SQLAlchemy 2.0: one flush.  2.1: session.delete(order) flushes the Note's delete, then queues it again """
        order = self.session.get(Order, 1)
        self.session.delete(order.NoteList[0])  # the Note's logic runs before the Order's cascade
        self.session.delete(order)
        self.session.commit()
        self.check(orders=1, items=2)

    def test_rolled_back_delete_can_be_repeated(self):
        for finish in (self.session.rollback, self.session.commit):
            order = self.session.get(Order, 1)
            assert len(order.NoteList) == 1
            self.session.delete(order)
            self.session.flush()
            finish()
        self.check(orders=1, items=2)


if __name__ == "__main__":
    unittest.main()
