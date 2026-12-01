from logic_bank.logic_bank import Rule
from examples.transition_constraint.db.models import Invoice, Customer


def _lock_on_completion(row, old_row, logic_row):
    """Invoice event: on completion, the invoice is locked (processed = 'Y')."""
    row.processed = 'Y'


def declare_logic():
    on_completion = lambda row: row.docstatus == 'CO'
    Rule.constraint(validate=Invoice, when_condition=on_completion, as_condition=lambda row: row.payment_method is not None, error_msg="The field payment method is mandatory and cannot be left empty", name="payment_method_check")
    Rule.constraint(validate=Invoice, when_condition=lambda row: row.docstatus == 'CO', as_condition=lambda row: row.line_count > 0, error_msg="Invoices need lines to be completed", name="has_lines_check")
    Rule.constraint(validate=Invoice, when_condition=on_completion, as_condition=lambda row: row.customer is None or row.customer.isactive == 'Y', error_msg="Business Partner used in transaction is inactive.", name="customer_active_check")
    Rule.early_row_event(on_class=Invoice, when_condition=on_completion, calling=_lock_on_completion, name="lock_on_completion")
