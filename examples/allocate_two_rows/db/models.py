# coding: utf-8
"""
Allocate where the allocation is two rows (1.34.10): a payment line (child of the payment) and a line detail under it
that points to the installment it pays.  No single row has both the payment and the installment as parents, as in
many ERP schemas (a payment line can carry several details, G/L items or credit with no installment at all).

Allocate creates the payment line, linked to the payment only (it has no relationship to Installment), and passes the
installment to the allocator, which inserts the detail.
"""

from logic_bank import logic_bank  # import this first - import ordering

from sqlalchemy import Column, Integer, String, Numeric, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


class Customer(Base):
    __tablename__ = 'Customer'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(30))
    InstallmentList = relationship("Installment", back_populates="customer")
    PaymentList = relationship("Payment", back_populates="customer")


class Installment(Base):
    """ Recipient: an amount due, paid oldest first. """
    __tablename__ = 'Installment'
    id = Column(Integer, primary_key=True, autoincrement=True)
    customer_id = Column(ForeignKey('Customer.id'))
    due = Column(String(10))
    amount = Column(Numeric(10, 2))
    paid_amount = Column(Numeric(10, 2), server_default="0")
    customer = relationship("Customer", back_populates="InstallmentList")
    LineDetailList = relationship("LineDetail", back_populates="installment")


class Payment(Base):
    """ Provider. """
    __tablename__ = 'Payment'
    id = Column(Integer, primary_key=True, autoincrement=True)
    customer_id = Column(ForeignKey('Customer.id'))
    amount = Column(Numeric(10, 2))
    allocated_amount = Column(Numeric(10, 2), server_default="0")
    amount_unallocated = Column(Numeric(10, 2))
    pay_through = Column(String(10))   # optional: pays only installments due by then (to test a declined recipient)
    customer = relationship("Customer", back_populates="PaymentList")
    PaymentLineList = relationship("PaymentLine", back_populates="payment")


class PaymentLine(Base):
    """ Allocation row: a line of the payment (no relationship to Installment). """
    __tablename__ = 'PaymentLine'
    id = Column(Integer, primary_key=True, autoincrement=True)
    payment_id = Column(ForeignKey('Payment.id'))
    amount = Column(Numeric(10, 2), server_default="0")
    payment = relationship("Payment", back_populates="PaymentLineList")
    LineDetailList = relationship("LineDetail", back_populates="payment_line")


class LineDetail(Base):
    """ The part of a line that pays one installment. """
    __tablename__ = 'LineDetail'
    id = Column(Integer, primary_key=True, autoincrement=True)
    payment_line_id = Column(ForeignKey('PaymentLine.id'))
    installment_id = Column(ForeignKey('Installment.id'))
    amount = Column(Numeric(10, 2))
    payment_line = relationship("PaymentLine", back_populates="LineDetailList")
    installment = relationship("Installment", back_populates="LineDetailList")
