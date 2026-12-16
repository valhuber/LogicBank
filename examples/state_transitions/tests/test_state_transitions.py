"""
Rule.state (1.35.00): actions change a state column; the transitions are data; every path is checked.
"""

import logging, sys, os

import sqlalchemy

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank
from logic_bank.util import ConstraintException

import examples.state_transitions.db.models as models
from examples.state_transitions.logic.rules_bank import STARTED, REVIEW, SUBMITTED, SHIPPED, CANCELLED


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

for i, name in [(STARTED, 'Started'), (REVIEW, 'Review'), (SUBMITTED, 'Submitted'), (SHIPPED, 'Shipped'),
                (CANCELLED, 'Cancelled')]:
    session.add(models.OrderState(id=i, name=name))
T = models.OrderTransition
session.add_all([
    T(from_state_id=None, action=None, to_state_id=STARTED),                            # a new Order is Started
    T(from_state_id=STARTED, action='submit', to_state_id=REVIEW, condition='green'),   # routed
    T(from_state_id=STARTED, action='submit', to_state_id=SUBMITTED),
    T(from_state_id=REVIEW, action='approve', to_state_id=SUBMITTED),
    T(from_state_id=REVIEW, action='reject', to_state_id=SUBMITTED),
    T(from_state_id=REVIEW, action=None, to_state_id=STARTED),                          # a direct change: send back
    T(from_state_id=SUBMITTED, action='ship', to_state_id=SHIPPED),
    T(from_state_id=STARTED, action='cancel', to_state_id=CANCELLED),
    T(from_state_id=SUBMITTED, action='expedite', to_state_id=SHIPPED, condition='green'),   # only a conditioned route
    T(from_state_id=SUBMITTED, action='cancel', to_state_id=CANCELLED),
])
session.commit()                                 # before activation: reference data

from examples.state_transitions.logic import rules_bank
constraint_events = []                           # what the app's constraint_event saw (GenAI-Logic: a 400 for the client)


def constraint_handler(message: str, constraint, logic_row):
    constraint_events.append(message)


LogicBank.activate(session=session, activator=rules_bank.declare_logic, constraint_event=constraint_handler)


def rejected(change, expected_msg: str) -> bool:
    try:
        change()
        session.commit()
    except ConstraintException as ce:
        session.rollback()
        assert expected_msg in str(ce), f"wrong message: {ce}"
        return True
    return False


def get(order_id):
    session.expire_all()
    return session.get(models.Order, order_id)


def new_order(green_units: int = 0) -> int:
    order = models.Order(notes="new")
    session.add(order)
    session.commit()
    if green_units:
        session.add(models.Item(order_id=order.id, quantity=green_units, green='yes'))
        session.commit()
    return order.id


def act(order_id, action, attribute="fulfillment_action"):
    order = get(order_id)
    setattr(order, attribute, action)            # the action alone: no other column changes
    session.commit()


def test_initial_states():
    order = get(new_order())
    assert order.fulfillment_state_id == STARTED and order.payment_status == 'Unpaid'
    assert rejected(lambda: session.add(models.Order(fulfillment_state_id=SHIPPED)), "a new row starts in")


def test_submit_routes():
    plain, green = new_order(green_units=3), new_order(green_units=11)
    act(plain, 'submit')
    act(green, 'submit')
    assert get(plain).fulfillment_state_id == SUBMITTED
    assert get(green).fulfillment_state_id == REVIEW


def test_action_not_allowed():
    order_id = new_order()
    assert rejected(lambda: act(order_id, 'ship'), "action ship is not allowed")
    assert get(order_id).fulfillment_state_id == STARTED


def test_direct_changes():
    order_id = new_order(green_units=11)
    assert rejected(lambda: setattr(get(order_id), 'fulfillment_state_id', SUBMITTED), "use the action submit")
    act(order_id, 'submit')
    order = get(order_id)
    order.fulfillment_state_id = STARTED          # Review -> Started is a direct change (action None)
    session.commit()
    assert get(order_id).fulfillment_state_id == STARTED


def test_action_readable_by_rules():
    approved, rejected_id = new_order(green_units=12), new_order(green_units=12)
    for each in (approved, rejected_id):
        act(each, 'submit')
    act(approved, 'approve')
    act(rejected_id, 'reject')
    assert get(approved).fulfillment_state_id == SUBMITTED and get(approved).approved_by == "manager"
    assert get(rejected_id).fulfillment_state_id == SUBMITTED and get(rejected_id).approved_by is None


def test_action_cleared_after_commit():
    order_id = new_order()
    act(order_id, 'submit')
    order = get(order_id)
    assert order.fulfillment_action is None
    order.notes = "edited"                        # a plain save does not repeat the action
    session.commit()
    assert get(order_id).fulfillment_state_id == SUBMITTED


def test_two_state_columns_and_cross_check():
    order_id = new_order()
    act(order_id, 'submit')
    assert rejected(lambda: act(order_id, 'ship'), "must be Paid before it is Shipped")
    act(order_id, 'invoice', "payment_action")
    act(order_id, 'pay', "payment_action")
    act(order_id, 'ship')
    order = get(order_id)
    assert (order.fulfillment_state_id, order.payment_status) == (SHIPPED, 'Paid')
    other = new_order()
    act(other, 'cancel', "payment_action")        # payment's cancel, not fulfillment's
    assert (get(other).payment_status, get(other).fulfillment_state_id) == ('Void', STARTED)


def test_route_reads_children_of_the_same_transaction():
    for order_first in (True, False):             # an Item added with the action: the route sees the adjusted sum
        order_id = new_order()
        order = get(order_id)
        item = models.Item(order_id=order_id, quantity=12, green='yes')
        if order_first:
            order.fulfillment_action = 'submit'
            session.add(item)
        else:
            session.add(item)
            order.fulfillment_action = 'submit'
        session.commit()
        assert get(order_id).fulfillment_state_id == REVIEW, f"order_first={order_first}"


def test_no_route():
    order_id = new_order(green_units=2)
    act(order_id, 'submit')
    assert rejected(lambda: act(order_id, 'expedite'), "no route from")
    assert get(order_id).fulfillment_state_id == SUBMITTED


def test_failure_calls_constraint_event():
    """ 1.35.01: a Rule.state failure calls the app's constraint_event, as Rule.constraint does (was: raised only) """
    order_id = new_order()
    constraint_events.clear()
    assert rejected(lambda: act(order_id, 'ship'), "action ship is not allowed")
    assert len(constraint_events) == 1 and "action ship is not allowed" in constraint_events[0], constraint_events



def test_state_rule_listed_as_fired():
    """ 1.35.03: Rule.state is listed in "These Rules Fired"; its action clean-up event is not """
    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())
    handler = Capture()
    logging.getLogger('logic_logger').addHandler(handler)
    try:
        act(new_order(), 'submit')
    finally:
        logging.getLogger('logic_logger').removeHandler(handler)
    text = "\n".join(lines)
    fired = text[text.rindex("These Rules Fired"):]
    assert "State Rule Order." in fired, fired
    assert "action_clear" not in fired and "_clear_action" not in fired, fired


def test_state_allows():
    """ 1.36.01: Rule.state_allows peeks: the target state, or None; same transitions and conditions; changes nothing """
    from logic_bank.logic_bank import Rule
    plain, green = new_order(green_units=3), new_order(green_units=11)
    order = get(plain)
    assert Rule.state_allows(order, models.Order.fulfillment_state_id, 'submit') == SUBMITTED   # allowed
    assert Rule.state_allows(order, models.Order.fulfillment_state_id, 'ship') is None          # not from Started
    assert Rule.state_allows(order, models.Order.fulfillment_state_id, 'fly') is None           # no such action
    assert Rule.state_allows(get(green), models.Order.fulfillment_state_id, 'submit') == REVIEW  # condition true
    assert Rule.state_allows(order, models.Order.payment_status, 'invoice') == 'Invoiced'       # a list of transitions
    order = get(plain)
    assert order.fulfillment_state_id == STARTED and order.fulfillment_action is None           # changed nothing
    assert order not in session.dirty
    act(plain, 'submit')
    assert Rule.state_allows(get(plain), models.Order.fulfillment_state_id, 'expedite') is None  # condition false, no route
    try:
        Rule.state_allows(get(plain), models.Order.notes, 'submit')
        assert False, "a column with no Rule.state should raise"
    except Exception as e:
        assert "no Rule.state is declared" in str(e), e


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
            print(f"PASS {name}")

