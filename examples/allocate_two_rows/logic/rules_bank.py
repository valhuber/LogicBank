from decimal import Decimal
from logic_bank.logic_bank import Rule
from logic_bank.extensions.allocate import Allocate
from examples.allocate_two_rows.db.models import Payment, PaymentLine, LineDetail, Installment


def open_installments(provider):
    """Recipients: the customer's installments with something still due, oldest first."""
    payment = provider.row
    rows = provider.session.query(Installment).filter(Installment.customer_id == payment.customer_id) \
        .order_by(Installment.due).all()
    return [each for each in rows if (each.amount or 0) > (each.paid_amount or 0)]


def allocate_to_installment(line_logic_row, payment_logic_row, installment) -> bool:
    """Allocator: the payment line takes the smaller of what the installment still owes and what the payment has
    left, as one line detail pointing to the installment; returns whether the payment has money left."""
    payment = payment_logic_row.row
    if payment.amount_unallocated is None:
        payment.amount_unallocated = payment.amount
    take = min(Decimal(installment.amount) - Decimal(installment.paid_amount or 0), Decimal(payment.amount_unallocated))
    if installment.due > (payment.pay_through or "9999-12-31"):   # declined: this payment does not cover it
        return False
    line_logic_row.insert(reason="Allocate payment line")
    detail_logic_row = line_logic_row.new_logic_row(LineDetail)
    detail_logic_row.link(to_parent=line_logic_row)
    detail_logic_row.row.installment = installment
    detail_logic_row.row.amount = take
    detail_logic_row.insert(reason="Allocate line detail")
    payment.amount_unallocated = Decimal(payment.amount_unallocated) - take
    return payment.amount_unallocated > 0


def declare_logic():
    Rule.sum(derive=PaymentLine.amount, as_sum_of=LineDetail.amount)
    Rule.sum(derive=Payment.allocated_amount, as_sum_of=PaymentLine.amount)
    Rule.sum(derive=Installment.paid_amount, as_sum_of=LineDetail.amount)
    Allocate(provider=Payment, recipients=open_installments, creating_allocation=PaymentLine,
             while_calling_allocator=allocate_to_installment, name="allocate_payment")
