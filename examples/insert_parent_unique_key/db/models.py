# coding: utf-8
"""
insert_parent where the parent's primary key is NOT the key the child joins on.

The parent is a group-by summary keyed by an application-generated id (a "surrogate" key, here a 32-character
UUID), and identified by a unique natural key (order_ref, tax). The child has no column holding the parent's id;
the relationship joins on the natural key, and is declared in the model only (no foreign key in the schema).
This is the shape of most enterprise legacy schemas - eg an order tax summary (id order_tax_id, unique on
(order_id, tax_id)), summed from the order lines' tax rows.

Before 1.34.07, insert_parent found the parent with session.get(<the child's join values>), which takes only the
primary key: it raised "Incorrect number of values in identifier".
"""

from logic_bank import logic_bank  # import this first - import ordering

import uuid
from sqlalchemy import Column, Integer, String, UniqueConstraint, and_
from sqlalchemy.orm import relationship, foreign
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


def new_id() -> str:
    """A 32-character application-generated key (UUID, no dashes, upper case)."""
    return uuid.uuid4().hex.upper()


class OrderTax(Base):
    """ Summary per order and tax: generated primary key, natural key (order_ref, tax). """
    __tablename__ = 'OrderTax'

    order_tax_id = Column(String(32), primary_key=True, default=new_id)
    order_ref = Column(String(16), nullable=False)
    tax = Column(String(16), nullable=False)
    tax_base = Column(Integer, server_default="0")
    line_count = Column(Integer, server_default="0")
    __table_args__ = (UniqueConstraint(order_ref, tax), {})


class LineTax(Base):
    """ One tax row per order line; no column holds OrderTax.order_tax_id. """
    __tablename__ = 'LineTax'

    line_tax_id = Column(String(32), primary_key=True, default=new_id)
    order_ref = Column(String(16), nullable=False)
    tax = Column(String(16), nullable=False)
    tax_base = Column(Integer)


# the relationship on the natural key - model only
_join = and_(foreign(LineTax.order_ref) == OrderTax.order_ref, foreign(LineTax.tax) == OrderTax.tax)
LineTax.order_tax = relationship(OrderTax, primaryjoin=_join, back_populates="LineTaxList")
OrderTax.LineTaxList = relationship(LineTax, primaryjoin=_join, back_populates="order_tax")
