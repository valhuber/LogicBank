# coding: utf-8
"""
Rule.state (1.35.00): an Order's fulfillment state, a foreign key to OrderState, moved by actions; the moves are rows
of OrderTransition (each a child of OrderState twice: from and to). Its payment status is a second state column, its
transitions a list. Item quantities of green products route Submit to review.
"""

from logic_bank import logic_bank  # import this first - import ordering

from sqlalchemy import Column, Integer, String, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


class OrderState(Base):
    __tablename__ = 'OrderState'
    id = Column(Integer, primary_key=True)
    name = Column(String(20), nullable=False)


class OrderTransition(Base):
    """ a move: from (None: a new Order), action (None: the state set directly), to, condition (a named lambda) """
    __tablename__ = 'OrderTransition'
    id = Column(Integer, primary_key=True, autoincrement=True)
    from_state_id = Column(ForeignKey('OrderState.id'))
    action = Column(String(20))
    to_state_id = Column(ForeignKey('OrderState.id'), nullable=False)
    condition = Column(String(20))
    from_state = relationship(OrderState, foreign_keys=[from_state_id])
    to_state = relationship(OrderState, foreign_keys=[to_state_id])


class Order(Base):
    __tablename__ = 'Order'
    id = Column(Integer, primary_key=True, autoincrement=True)
    fulfillment_state_id = Column(ForeignKey('OrderState.id'))
    payment_status = Column(String(16))
    notes = Column(String(100))
    green_quantity = Column(Integer, server_default="0")
    approved_by = Column(String(32))
    ItemList = relationship("Item", back_populates="order")


class Item(Base):
    __tablename__ = 'Item'
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(ForeignKey('Order.id'), nullable=False)
    quantity = Column(Integer, nullable=False)
    green = Column(String(3), server_default="no")
    order = relationship("Order", back_populates="ItemList")
