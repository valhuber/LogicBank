# coding: utf-8
"""
Transition constraints: a check a document must pass to change status (eg, to be completed), not a condition that
must hold in every state. 1.34.09: Rule.constraint(when_condition=...) checks the constraint only on the change that
makes when_condition True (it was False, or the row is new); the same when_condition on early_row_event, row_event
and commit_row_event calls the event only on that change (eg, lock the document on completion).

A static constraint (as_condition alone) would also reject later changes of completed documents that predate the
rule (legacy data), and could not tell "being completed" from "already completed".
"""

from logic_bank import logic_bank  # import this first - import ordering

from sqlalchemy import Column, Integer, String, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


class Customer(Base):
    __tablename__ = 'Customer'

    id = Column(Integer, primary_key=True, autoincrement=True)
    isactive = Column(String(1), nullable=False, server_default="Y")
    InvoiceList = relationship("Invoice", back_populates="customer")


class Invoice(Base):
    """ A document with a status: DR (draft) or CO (completed). """
    __tablename__ = 'Invoice'

    id = Column(Integer, primary_key=True, autoincrement=True)
    docstatus = Column(String(2), nullable=False, server_default="DR")
    payment_method = Column(String(16))
    line_count = Column(Integer, server_default="0")
    notes = Column(String(100))
    processed = Column(String(1), server_default="N")
    customer_id = Column(ForeignKey('Customer.id'))
    customer = relationship("Customer", back_populates="InvoiceList")
