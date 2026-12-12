# coding: utf-8
"""
Rule.formula(when_condition=) (1.35.02): a column SET ON an event. The formula runs only on the change that makes
when_condition True (False before, or a new row); otherwise the column keeps its value.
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
    submitted_note = Column(String(120))     # set on: status becomes submitted (records the notes at that moment)
    submit_count = Column(Integer, server_default="0")  # set on: status becomes submitted (calling=, reads its value)
    approval = Column(String(120))           # set on: review -> submitted (two-argument when_condition)
    is_submitted = Column(String(1))         # plain formula over submitted_note: shows the set-on value feeds rules
