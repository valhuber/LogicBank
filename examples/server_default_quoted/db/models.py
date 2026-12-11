# coding: utf-8
"""
Schema for the quoted-server-default regression suite (see
system/LogicBank-Internal-Dev/server-default-quoted-issue-41.md, GitHub issue #41).

Columns as rebuild-from-database (sqlacodegen) generates them from SQLite DDL such as
    fulfillment_status TEXT DEFAULT 'Started'
The server_default is the SQL text, quotes included: text("'Started'"). LogicBank applies server defaults to a new
row before its rules run, and used that text as the value, quotes included.
"""

from sqlalchemy import Column, Integer, String, Numeric, text
from sqlalchemy.ext.declarative import declarative_base

from logic_bank import logic_bank  # import this first - import ordering

Base = declarative_base()
metadata = Base.metadata


class Order(Base):
    __tablename__ = 'order'

    id = Column(Integer, primary_key=True)
    status = Column(String, server_default=text("'Started'"))           # quoted SQL literal
    owner = Column(String, server_default=text("'O''Brien'"))           # SQL-escaped quote inside
    plain = Column(String, server_default="Plain")                      # declared in Python: not SQL text
    quantity = Column(Integer, server_default=text("'5'"))              # numeric default written quoted
    rate = Column(Numeric(7, 4), server_default=text("0.25"))           # unquoted number
