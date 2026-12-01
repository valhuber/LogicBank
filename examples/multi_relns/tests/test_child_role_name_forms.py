"""
1.34.10: Rule.sum / Rule.count child_role_name accepts either form, and rejects an unknown name.

    - the parent's collection name (EmployeeWorksForList), as this example's rules declare it
    - the child's relationship name (works_for_dept), the form Rule.copy uses

Before 1.34.10 the child's name was stored as given and never matched the parent's collection name the engine looks
up, so the sum or count was silently never adjusted; a misspelled name was accepted the same way.
"""
import logic_bank_utils.util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import Rule  # import first - import ordering
from logic_bank.rule_type.sum import Sum
from logic_bank.rule_type.count import Count
import examples.multi_relns.db.models as models

# one rule per derived column (the rule bank rejects a second derivation of a column)
total = Sum(derive=models.Department.works_for_salary_total, as_sum_of=models.Employee.salary, where=None,
            child_role_name="EmployeeWorksForList")                         # the parent's collection name
assert total._load_error is None and total._child_role_name == "EmployeeWorksForList", total._child_role_name
count = Count(derive=models.Department.works_for_count, as_count_of=models.Employee, where=None,
              child_role_name="works_for_dept")                             # the child's relationship name
assert count._load_error is None and count._child_role_name == "EmployeeWorksForList", count._child_role_name
on_loan = Sum(derive=models.Department.on_loan_salary_total, as_sum_of=models.Employee.salary, where=None,
              child_role_name="on_loan_dept")                               # the child's name, other role
assert on_loan._load_error is None and on_loan._child_role_name == "EmployeeOnLoanList", on_loan._child_role_name
print("both forms resolve to the parent's collection name (sum and count, both roles)")

bad = Count(derive=models.Department.on_loan_count, as_count_of=models.Employee, where=None,
            child_role_name="on_loan_dpt")                                  # misspelled
assert bad._load_error is not None and "on_loan_dpt" in bad._load_error, "a misspelled name was accepted"
print(f"misspelled name rejected: {bad._load_error}")

print("\ntest_child_role_name_forms: all tests passed\n")
