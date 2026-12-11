from logic_bank.logic_bank import Rule
from examples.condition_logic_row.db.models import Order


def _mark_direct_submit(row, old_row, logic_row):
    """Order event: an order submitted straight from started is marked direct_submit = 'Y'."""
    row.direct_submit = 'Y'


notes_published = []   # the test reads it: one entry per after-flush publish


def _publish_notes_change(row, old_row, logic_row):
    """Order publish: records (id, notes) each time a started order's notes change (stands in for a message)."""
    notes_published.append((row.id, row.notes))


def declare_logic():
    # as_condition(row, logic_row): is_inserted(), and are_attributes_changed() for a lock
    Rule.constraint(validate=Order, as_condition=lambda row, logic_row: not logic_row.is_inserted() or row.status == 'started', error_msg="A new Order must be started", name="new_is_started")
    Rule.constraint(validate=Order, as_condition=lambda row, logic_row: row.status == 'started' or not logic_row.are_attributes_changed([Order.notes]), error_msg="Order {row.id} is {row.status}: notes cannot be changed", name="notes_locked")

    # when_condition(row, logic_row): the edge is written in the lambda, from one state to another
    Rule.constraint(validate=Order, when_condition=lambda row, logic_row: logic_row.is_updated() and logic_row.old_row.status == 'review' and row.status == 'submitted', as_condition=lambda row: row.approved_by is not None, error_msg="A reviewed Order needs an approver to be submitted", name="review_needs_approver")
    Rule.early_row_event(on_class=Order, when_condition=lambda row, logic_row: logic_row.is_updated() and logic_row.old_row.status == 'started' and row.status == 'submitted', calling=_mark_direct_submit, name="mark_direct_submit")

    # if_condition(row, logic_row): on every commit for which it is True (after flush)
    Rule.after_flush_row_event(on_class=Order, if_condition=lambda row, logic_row: len(logic_row.are_attributes_changed([Order.notes])) > 0, calling=_publish_notes_change, name="publish_notes_change")
