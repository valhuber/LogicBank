"""
Form validation helpers (1.36.00): RuleExtension.keep_old_if_empty, Rule.required, and collect=True.
"""

import logging, sys, os
from decimal import Decimal

import sqlalchemy

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank
from logic_bank.util import ConstraintException

import examples.form_validation.db.models as models


def setup_logging():
    logic_logger = logging.getLogger('logic_logger')
    logic_logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter('%(message)s - %(asctime)s - %(name)s - %(levelname)s'))
    logic_logger.addHandler(handler)


setup_logging()
basedir = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))
db_file = os.path.join(basedir, "db/database.db")
if os.path.exists(db_file):
    os.remove(db_file)
engine = sqlalchemy.create_engine("sqlite:///" + db_file, echo=False)
models.metadata.create_all(engine)
session_maker = sqlalchemy.orm.sessionmaker()
session_maker.configure(bind=engine)
session = session_maker()

from examples.form_validation.logic import rules_bank
LogicBank.activate(session=session, activator=rules_bank.declare_logic)


def failure(change) -> ConstraintException:
    try:
        change()
        session.commit()
    except ConstraintException as ce:
        session.rollback()
        return ce
    raise AssertionError("change was accepted")


print("\nTest 1 - keep_old_if_empty: blanks and zero keep the stored values; the formula sees them")
shipment = models.Shipment(entry_location="YVR", remarks="fragile", declared_value=Decimal("100.00"))
session.add(shipment)
session.commit()
shipment_id = shipment.id
s = session.get(models.Shipment, shipment_id)
s.entry_location, s.remarks, s.declared_value = "  ", None, Decimal("0")
session.commit()
s = session.get(models.Shipment, shipment_id)
assert (s.entry_location, s.remarks, s.declared_value) == ("YVR", "fragile", Decimal("100.00")), \
    f"values not kept: {s.entry_location!r} {s.remarks!r} {s.declared_value!r}"
assert s.location_label == "Entry at YVR", s.location_label

print("\nTest 2 - keep_old_if_empty: a real value replaces; insert is unaffected")
s.entry_location = "YYZ"
session.commit()
assert session.get(models.Shipment, shipment_id).location_label == "Entry at YYZ"
blank = models.Shipment(entry_location=None)
session.add(blank)
session.commit()
assert blank.entry_location is None

print("\nTest 3 - required (collected): one failure per rule, naming every empty column")
ce = failure(lambda: session.add(models.Party(shipment_id=shipment_id, name="Acme", role='S')))
assert "required: city, country" in str(ce), str(ce)
assert len(ce.failures) == 1 and ce.failures[0]["class"] == "Party", ce.failures

print("\nTest 4 - required when: state and postal code only for US / CA; any_of fax or email for importers")
session.add(models.Party(shipment_id=shipment_id, name="Ok", city="Paris", country="FR", role='S'))
session.commit()
ce = failure(lambda: session.add(models.Party(shipment_id=shipment_id, name="Imp", city="Austin", country="US", role='I')))
messages = str(ce).split("\n")
assert any("required: state, postal_code" in m for m in messages), messages
assert any("required: fax or email" in m for m in messages), messages
assert len(ce.failures) == 2, ce.failures

print("\nTest 5 - collect: failures on parent and child in one transaction, one exception, no after-flush event")
published_before = len(rules_bank.published)
def submit_incomplete():
    s = session.get(models.Shipment, blank.id)
    s.status = 'SU'
    session.add(models.Party(shipment_id=blank.id, name="Bad", city="Lyon", country="FR", role='S', email="nope"))
ce = failure(submit_incomplete)
classes = sorted(f["class"] for f in ce.failures)
assert classes == ["Party", "Shipment"], ce.failures
assert any("required: entry_location, declared_value" in f["message"] for f in ce.failures), ce.failures
assert any("email nope is not valid" in f["message"] for f in ce.failures), ce.failures
assert len(rules_bank.published) == published_before, "after-flush event ran for a failed transaction"

print("\nTest 6 - required when is a condition, checked on every change while True (not a transition)")
s = session.get(models.Shipment, blank.id)
s.entry_location, s.declared_value, s.status = "YUL", Decimal("5"), 'SU'
session.commit()
s = session.get(models.Shipment, blank.id)
s.remarks = "later edit"
session.commit()
us = models.Party(shipment_id=blank.id, name="US Co", city="Austin", country="US", state="TX", postal_code="78701", role='S')
session.add(us)
session.commit()
us_id = us.id
def clear_state():
    session.get(models.Party, us_id).state = None
ce = failure(clear_state)
assert "required: state" in str(ce), str(ce)

print("\nTest 7 - missing(): the helper behind Rule.required")
from logic_bank.exec_row_logic.logic_row import LogicRow
row = models.Party(name="", city="X", country=None)
class FakeLogicRow: pass
fake = FakeLogicRow(); fake.row = row
assert LogicRow.missing(fake, [models.Party.name, models.Party.city, models.Party.country]) == ["name", "country"]

print("\nTest 8 - copy_row initialize_target: the audit row records the old status as well as the new")
audits = session.query(models.ShipmentAudit).filter(models.ShipmentAudit.shipment_id == blank.id).all()
assert [(a.old_status, a.status, a.entry_location) for a in audits] == [("DR", "SU", "YUL")], \
    [(a.old_status, a.status, a.entry_location) for a in audits]
s = session.get(models.Shipment, blank.id)
s.status = 'DR'
session.commit()
audits = session.query(models.ShipmentAudit).filter(models.ShipmentAudit.shipment_id == blank.id).order_by(models.ShipmentAudit.id).all()
assert [(a.old_status, a.status) for a in audits] == [("DR", "SU"), ("SU", "DR")], [(a.old_status, a.status) for a in audits]

print("\nTest 9 - collect: a row re-checked as its children adjust it reports a failure once, with the latest message (1.36.05)")
def bad_with_parties():
    bad = models.Shipment(remarks="bad")
    bad.PartyList = [models.Party(name=f"P{i}", city="Lyon", country="FR", role='S') for i in range(2)]
    session.add(bad)
ce = failure(bad_with_parties)
assert str(ce) == "Remarks are not valid, with 2 parties", str(ce)
assert len(ce.failures) == 1 and set(ce.failures[0]) == {"class", "key", "constraint", "message", "error_attributes"}, ce.failures

print("\nTest 10 - collect: the same failure on two rows is reported for each")
def two_bad_parties():
    for i in range(2):
        session.add(models.Party(shipment_id=shipment_id, name="Same", city="Lyon", country="FR", role='S', email="nope"))
ce = failure(two_bad_parties)
assert len(ce.failures) == 2, ce.failures

print("\nTest 11 - withdrawn: a check that fails before the children arrive, and passes after (1.36.05)")
session.add(models.Shipment(remarks="needs party", PartyList=[models.Party(name="P", city="Lyon", country="FR", role='S')]))
session.commit()
ce = failure(lambda: session.add(models.Shipment(remarks="needs party")))
assert str(ce) == "A party is required", str(ce)

print("\nform_validation: all tests passed")
