# coding: utf-8
"""
Parent cascade re-chaining (issue #40, fixed in 1.34.11).

A child formula reads a parent attribute (Item.amount reads row.order.discount). Changing that attribute cascades to
the children, which adjust the parent's sum (Order.total). Rules that depend on the adjusted sum must then run:
formulas and constraints on the parent, and sums and counts on the grandparent. Before 1.34.11 they did not (the
adjustment's chaining was deferred to the parent's own pass, which was already past them), so wrong values were
committed with no error.
"""

from logic_bank import logic_bank  # import this first - import ordering

from sqlalchemy import Column, Integer, Numeric, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


class Customer(Base):
    __tablename__ = 'Customer'

    id = Column(Integer, primary_key=True, autoincrement=True)
    balance = Column(Numeric(12, 2), default=0)
    big_order_count = Column(Integer, default=0)
    OrderList = relationship("Order", back_populates="customer")


class Order(Base):
    __tablename__ = 'Order'

    id = Column(Integer, primary_key=True, autoincrement=True)
    customer_id = Column(ForeignKey('Customer.id'))
    discount = Column(Numeric(5, 2), default=0)
    total = Column(Numeric(12, 2), default=0)
    with_tax = Column(Numeric(12, 2), default=0)
    customer = relationship("Customer", back_populates="OrderList")
    ItemList = relationship("Item", back_populates="order")


class Item(Base):
    __tablename__ = 'Item'

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(ForeignKey('Order.id'))
    price = Column(Numeric(12, 2))
    amount = Column(Numeric(12, 2), default=0)
    order = relationship("Order", back_populates="ItemList")
