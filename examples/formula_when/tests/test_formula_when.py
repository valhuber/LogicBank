"""
Rule.formula(when_condition=) (1.35.02): the column is set on the change that makes when_condition True, and keeps its
value otherwise. A plain formula would re-derive submitted_note when notes change; this one does not.
"""

import logging, sys, os

import sqlalchemy

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank

import examples.formula_when.db.models as models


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

from examples.formula_when.logic import rules_bank
LogicBank.activate(session=session, activator=rules_bank.declare_logic)


def get(order_id):
    session.expire_all()
    return session.get(models.Order, order_id)   # loaded, so a change has an old value (as an API update does)


print("\nTest 1 - insert, condition False: the column is not set")
order = models.Order(status='started', notes="a")
session.add(order)
session.commit()
oid = order.id
o = get(oid)
assert o.submitted_note is None and (o.submit_count or 0) == 0 and o.is_submitted == 'N', f"set on insert: {o.submitted_note}"

print("\nTest 2 - a change that leaves it False: still not set")
get(oid).notes = "b"
session.commit()
assert get(oid).submitted_note is None, "set while not submitted"

print("\nTest 3 - the edge (started -> submitted): set, and a plain formula reading it re-derives")
get(oid).status = 'submitted'
session.commit()
o = get(oid)
assert o.submitted_note == "submitted with b", f"not set on the edge: {o.submitted_note}"
assert o.submit_count == 1, f"calling= form not run once: {o.submit_count}"
assert o.is_submitted == 'Y', "plain formula did not see the set-on value"
assert o.approval is None, "two-argument edge (review -> submitted) fired on started -> submitted"

print("\nTest 4 - inputs change while it stays True: the value is kept (a plain formula would re-derive)")
get(oid).notes = "c"
session.commit()
o = get(oid)
assert o.submitted_note == "submitted with b", f"re-derived after the edge: {o.submitted_note}"
assert o.submit_count == 1, f"calling= form ran again: {o.submit_count}"

print("\nTest 5 - leave and re-enter: set again (a new edge)")
get(oid).status = 'review'
session.commit()
assert get(oid).submitted_note == "submitted with b", "changed on leaving"
o = get(oid)
o.approved_by = "u2"
o.status = 'submitted'
session.commit()
o = get(oid)
assert o.submitted_note == "submitted with c", f"not set again on re-entry: {o.submitted_note}"
assert o.submit_count == 2, f"calling= form not run on re-entry: {o.submit_count}"
assert o.approval == "approved by u2", f"two-argument edge (review -> submitted) not set: {o.approval}"

print("\nTest 6 - insert with the condition True: set on insert")
order2 = models.Order(status='submitted', notes="x")
session.add(order2)
session.commit()
o = get(order2.id)
assert o.submitted_note == "submitted with x" and o.submit_count == 1, f"not set on insert: {o.submitted_note}"

print("\ntest_formula_when: all tests passed\n")
