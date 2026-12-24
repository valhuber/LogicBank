from datetime import datetime

from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.logic_bank import Rule
from examples.custom_exceptions.db.models import Customer, Order, Payment, PaymentAllocation


def declare_logic():
    """
    activate, then rules applied on commit

    automatically invoked, ordered and optimized
    """

    Rule.constraint(validate=Customer,
                    error_msg="balance ({row.Balance}) exceeds CreditLimit ({row.CreditLimit})",
                    as_condition=lambda row: row.Balance <= row.CreditLimit,
                    error_attributes=[Customer.CreditLimit, Customer.Balance])

    Rule.sum(derive=Customer.Balance, as_sum_of=Order.AmountTotal)

    def handle_all(logic_row: LogicRow):
        row = logic_row.row
        if logic_row.ins_upd_dlt == "ins" and hasattr(row, "CreatedOn"):
            row.CreatedOn = datetime.datetime.now()
            logic_row.log("early_row_event_all_classes - handle_all sets 'Created_on"'')

        # client changes to derivations need no check here: LogicBank ignores them (1.36.04, examples/derived_unalterable)

    Rule.early_row_event_all_classes(early_row_event_all_classes=handle_all)
