"""
insert_parent when the parent's primary key is an application-generated id and the child joins on a unique
natural key (see db/models.py). 1.34.07: the parent is found by the relationship's join columns - a parent
inserted earlier in the same transaction, else a query - when they are not the primary key; the new parent's
id comes from its column default at flush.
"""

import logging, sys, os
from shutil import copyfile

import sqlalchemy

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank
from logic_bank.util import prt

import examples.insert_parent_unique_key.db.models as models


def copy_db_from_gold():
    basedir = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))
    copyfile(src=os.path.join(basedir, "db/database-gold.db"), dst=os.path.join(basedir, "db/database.db"))


def setup_logging():
    logic_logger = logging.getLogger('logic_logger')
    logic_logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter('%(message)s - %(asctime)s - %(name)s - %(levelname)s'))
    logic_logger.addHandler(handler)


setup_logging()
copy_db_from_gold()

basedir = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))
engine = sqlalchemy.create_engine("sqlite:///" + os.path.join(basedir, "db/database.db"), echo=False)
session_maker = sqlalchemy.orm.sessionmaker()
session_maker.configure(bind=engine)
session = session_maker()

from examples.insert_parent_unique_key.logic.rules_bank import declare_logic
LogicBank.activate(session=session, activator=declare_logic)


def order_taxes(order_ref, tax):
    return session.query(models.OrderTax).filter_by(order_ref=order_ref, tax=tax).all()


print("\nTest 1 - first line for (O1, VAT): insert_parent creates the summary, with a generated key")
session.add(models.LineTax(order_ref="O1", tax="VAT", tax_base=100))
session.commit()
found = order_taxes("O1", "VAT")
assert len(found) == 1, f"expected one summary, found {len(found)}"
assert found[0].tax_base == 100 and found[0].line_count == 1, "summary not adjusted"
assert len(found[0].order_tax_id) == 32, "summary key not generated"
print("\n" + prt("Test 1 -- passes"))

print("\nTest 2 - second line, separate transaction: the summary is found by its natural key and adjusted")
session.add(models.LineTax(order_ref="O1", tax="VAT", tax_base=50))
session.commit()
found = order_taxes("O1", "VAT")
assert len(found) == 1, f"summary created twice: {len(found)}"
assert found[0].tax_base == 150 and found[0].line_count == 2, "summary not adjusted"
print("\n" + prt("Test 2 -- passes"))

print("\nTest 3 - two lines for a NEW (O2, VAT) in one transaction: one summary, reused while pending")
session.add(models.LineTax(order_ref="O2", tax="VAT", tax_base=10))
session.add(models.LineTax(order_ref="O2", tax="VAT", tax_base=20))
session.commit()
found = order_taxes("O2", "VAT")
assert len(found) == 1, f"expected one summary, found {len(found)}"
assert found[0].tax_base == 30 and found[0].line_count == 2, "summary not adjusted"
print("\n" + prt("Test 3 -- passes"))

print("\nTest 4 - a different tax on the same order creates a separate summary; the others are untouched")
session.add(models.LineTax(order_ref="O1", tax="GST", tax_base=7))
session.commit()
gst = order_taxes("O1", "GST")
assert len(gst) == 1 and gst[0].tax_base == 7 and gst[0].line_count == 1, "GST summary wrong"
vat = order_taxes("O1", "VAT")[0]
assert vat.tax_base == 150 and vat.line_count == 2, "VAT summary disturbed"
print("\n" + prt("Test 4 -- passes"))

print("\nTest 5 - update and delete adjust the summary found by the natural key")
line = session.query(models.LineTax).filter_by(order_ref="O1", tax="VAT", tax_base=50).one()
line.tax_base = 60
session.commit()
assert order_taxes("O1", "VAT")[0].tax_base == 160, "update did not adjust the summary"
session.delete(line)
session.commit()
vat = order_taxes("O1", "VAT")[0]
assert vat.tax_base == 100 and vat.line_count == 1, "delete did not adjust the summary"
print("\n" + prt("Test 5 -- passes"))

print("\n" + prt("ALL insert_parent_unique_key TESTS PASS"))
