# coding: utf-8
"""
Condition lambdas with logic_row (1.34.13): as_condition, if_condition and when_condition may take (row, logic_row)
as well as (row). logic_row gives the lambda old_row, is_inserted() / is_updated() / is_deleted() and
are_attributes_changed(), so a check on how the row changed is a one-line lambda, not a calling= function.

when_condition(row, logic_row) states the edge itself ("from review to submitted"), so it is evaluated once and fires
when True; when_condition(row) keeps its meaning (fires on the change that makes it True).
"""

from logic_bank import logic_bank  # import this first - import ordering

from sqlalchemy import Column, Integer, String
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


class Order(Base):
    """ An order moving through states: started, review, submitted. """
    __tablename__ = 'Order'

    id = Column(Integer, primary_key=True, autoincrement=True)
    status = Column(String(16), nullable=False)
    notes = Column(String(100))
    approved_by = Column(String(32))
    direct_submit = Column(String(1), server_default="N")   # set by an event: went started -> submitted
