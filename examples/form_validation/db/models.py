# coding: utf-8
"""
Form validation helpers (1.36.00): a legacy-style form, a Shipment and its Parties.

- RuleExtension.keep_old_if_empty: the form saves every field, blanks included; a blank keeps the stored value.
- Rule.required: required fields, conditional (state when the country is US or CA), at least one of (fax or email).
- collect=True (the default for Rule.required): one exception reports every failure in the transaction.
"""

from logic_bank import logic_bank  # import this first - import ordering

from sqlalchemy import Column, Integer, String, Numeric, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()
metadata = Base.metadata


class Shipment(Base):
    """ status: DR (draft) or SU (submitted) """
    __tablename__ = 'Shipment'

    id = Column(Integer, primary_key=True, autoincrement=True)
    status = Column(String(2), server_default="DR")
    entry_location = Column(String(20))
    remarks = Column(String(100))
    declared_value = Column(Numeric(15, 2))
    location_label = Column(String(40))             # formula: reads entry_location (restored before formulas run)
    party_count = Column(Integer, server_default="0")   # count: each Party insert re-checks the Shipment (1.36.05)
    PartyList = relationship("Party", back_populates="shipment")
    ShipmentAuditList = relationship("ShipmentAudit", back_populates="shipment")


class Party(Base):
    __tablename__ = 'Party'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(ForeignKey('Shipment.id'))
    role = Column(String(1))                        # I importer, S vendor
    name = Column(String(40))
    city = Column(String(40))
    country = Column(String(2))
    state = Column(String(2))
    postal_code = Column(String(10))
    fax = Column(String(20))
    email = Column(String(40))
    shipment = relationship("Shipment", back_populates="PartyList")


class ShipmentAudit(Base):
    """ copy_row target (1.36.01): status and entry_location are like-named; old_status comes from initialize_target """
    __tablename__ = 'ShipmentAudit'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(ForeignKey('Shipment.id'))
    status = Column(String(2))
    entry_location = Column(String(20))
    old_status = Column(String(2))
    shipment = relationship("Shipment", back_populates="ShipmentAuditList")
