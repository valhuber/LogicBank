import sys, unittest
import logic_bank_utils.util as logic_bank_utils
from datetime import datetime
from decimal import Decimal

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

if __name__ == '__main__':
    print("\nStarted from cmd line - launch unittest and exit\n")
    sys.argv = [sys.argv[0]]
    unittest.main(module="examples.server_default_quoted.tests.test_server_default_quoted")
    exit(0)
else:
    print("Started from unittest: " + __name__)
    import sqlalchemy
    from sqlalchemy.orm import sessionmaker
    from logic_bank.logic_bank import Rule, LogicBank
    from examples.server_default_quoted.db.models import Order, Base

    print("\n" + sys_env_info + "\n\n")


class Test(unittest.TestCase):
    """
    Regression test for GitHub issue #41: a server default written as SQL text with quotes (text("'Started'"), as rebuild-from-database
    generates from `TEXT DEFAULT 'Started'`) was applied to new rows with its quotes, so status was the 9-character
    "'Started'" and a rule testing status == 'Started' failed. Found in a GenAI-Logic build (basic_demo_states,
    Dec 2026), which had to set its state columns in insert events instead of relying on the defaults.
    """

    def setUp(self):
        self.engine = sqlalchemy.create_engine("sqlite:///:memory:", echo=False)
        Base.metadata.create_all(self.engine)
        self.seen_by_rule = {}

        def declare_logic():
            def check_status(row, old_row, logic_row):
                """Order constraint: records the status the rules see (after defaults), and requires Started."""
                status = row.status
                self.seen_by_rule['status'] = status
                return status == 'Started'
            Rule.constraint(validate=Order, calling=check_status, error_msg="status is {row.status}", name="status_is_started")

        self.session = sessionmaker(bind=self.engine)()
        LogicBank.activate(session=self.session, activator=declare_logic)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_quoted_string_default_is_unquoted(self):
        order = Order()
        self.session.add(order)
        self.session.commit()        # was: ConstraintException, status was "'Started'"
        self.assertEqual(self.seen_by_rule['status'], 'Started', "rules must see the default without its quotes")
        self.session.refresh(order)
        self.assertEqual(order.status, 'Started')

    def test_escaped_quote_inside(self):
        order = Order()
        self.session.add(order)
        self.session.commit()
        self.session.refresh(order)
        self.assertEqual(order.owner, "O'Brien", "a doubled quote inside a SQL literal is one quote")

    def test_python_string_default_unchanged(self):
        order = Order()
        self.session.add(order)
        self.session.commit()
        self.session.refresh(order)
        self.assertEqual(order.plain, 'Plain')

    def test_numeric_defaults(self):
        order = Order()
        self.session.add(order)
        self.session.commit()
        self.session.refresh(order)
        self.assertEqual(order.quantity, 5, "a quoted numeric default is converted, not skipped")
        self.assertEqual(Decimal(str(order.rate)), Decimal('0.25'))

    def test_client_value_wins(self):
        order = Order(status='Started', owner='Val')
        self.session.add(order)
        self.session.commit()
        self.session.refresh(order)
        self.assertEqual(order.owner, 'Val', "defaults apply only to columns the client left None")


if __name__ == '__main__':
    unittest.main()
