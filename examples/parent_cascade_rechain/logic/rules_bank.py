from logic_bank.logic_bank import Rule
from examples.parent_cascade_rechain.db.models import Customer, Order, Item


def declare_logic():
    Rule.formula(derive=Item.amount, as_expression=lambda row: row.price * (1 - row.order.discount / 100))  # reads the parent: cascades
    Rule.sum(derive=Order.total, as_sum_of=Item.amount)
    Rule.formula(derive=Order.with_tax, as_expression=lambda row: row.total * 2)                         # parent formula on the sum
    Rule.sum(derive=Customer.balance, as_sum_of=Order.total)                                             # grandparent sum
    Rule.count(derive=Customer.big_order_count, as_count_of=Order, where=lambda row: row.total >= 90)    # grandparent count, where
    Rule.constraint(validate=Order, as_condition=lambda row: row.discount < 50 or row.total >= 80,
                    error_msg="minimum total is 80", name="minimum_total_check")                         # parent constraint on the sum
