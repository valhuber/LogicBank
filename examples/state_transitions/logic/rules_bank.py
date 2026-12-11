from logic_bank.logic_bank import Rule
from examples.state_transitions.db import models

STARTED, REVIEW, SUBMITTED, SHIPPED, CANCELLED = 1, 2, 3, 4, 5

PAYMENT_TRANSITIONS = [                         # (from, action, to): a list works as well as a table
    (None, None, 'Unpaid'),
    ('Unpaid', 'invoice', 'Invoiced'),
    ('Invoiced', 'pay', 'Paid'),
    ('Unpaid', 'cancel', 'Void'),               # same action name as fulfillment's cancel: a separate attribute
    ('Invoiced', 'cancel', 'Void'),
]


def _record_approver(row, old_row, logic_row):
    """Order event: an approved discount records its approver (the action, not the state, says which it was)."""
    row.approved_by = "manager"


def declare_logic():
    Rule.sum(derive=models.Order.green_quantity, as_sum_of=models.Item.quantity, where=lambda row: row.green == 'yes')
    Rule.state(column=models.Order.fulfillment_state_id, action="fulfillment_action",
               transitions=models.OrderTransition,
               conditions={"green": lambda row: row.green_quantity > 10})
    Rule.state(column=models.Order.payment_status, action="payment_action", transitions=PAYMENT_TRANSITIONS)
    # the action is readable by the row's other rules: both approve and reject go review -> submitted
    Rule.early_row_event(on_class=models.Order, calling=_record_approver,
                         when_condition=lambda row: row.fulfillment_action == 'approve', name="record_approver")
    # a check across the two states
    Rule.constraint(validate=models.Order, when_condition=lambda row: row.fulfillment_state_id == SHIPPED,
                    as_condition=lambda row: row.payment_status == 'Paid', error_msg="An Order must be Paid before it is Shipped",
                    name="ship_requires_paid")
