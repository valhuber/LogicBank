from logic_bank.logic_bank import Rule
from examples.formula_when.db.models import Order


def _count_submits(row, old_row, logic_row):
    """Derive submit_count: one more each time the order is submitted."""
    return (row.submit_count or 0) + 1


def declare_logic():
    # one-argument when_condition: on the change that makes it True (or a new row for which it is True)
    Rule.formula(derive=Order.submitted_note, as_expression=lambda row: f"submitted with {row.notes}", when_condition=lambda row: row.status == 'submitted')
    Rule.formula(derive=Order.submit_count, calling=_count_submits, when_condition=lambda row: row.status == 'submitted')

    # two-argument when_condition: the lambda states the edge (from review to submitted)
    Rule.formula(derive=Order.approval, as_expression=lambda row: f"approved by {row.approved_by}", when_condition=lambda row, logic_row: logic_row.is_updated() and logic_row.old_row.status == 'review' and row.status == 'submitted')

    # a plain formula reading the set-on column: re-derives when it is set
    Rule.formula(derive=Order.is_submitted, as_expression=lambda row: 'Y' if row.submitted_note is not None else 'N')
