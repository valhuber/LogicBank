from logic_bank.logic_bank import Rule
from examples.insert_parent_unique_key.db.models import OrderTax, LineTax


def declare_logic():
    Rule.sum(derive=OrderTax.tax_base, as_sum_of=LineTax.tax_base, insert_parent=True)
    Rule.count(derive=OrderTax.line_count, as_count_of=LineTax, insert_parent=True)
