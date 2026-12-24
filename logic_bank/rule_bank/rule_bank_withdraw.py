import re
from typing import TypedDict, List

import sqlalchemy
from sqlalchemy.orm import object_mapper

from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.rule_bank.rule_bank import RuleBank, TableRules
from logic_bank.rule_type.aggregate import Aggregate
from logic_bank.rule_type.constraint import Constraint
from logic_bank.rule_type.derivation import Derivation
from logic_bank.rule_type.copy import Copy
from logic_bank.rule_type.count import Count
from logic_bank.rule_type.formula import Formula
from logic_bank.rule_type.parent_check import ParentCheck
from logic_bank.rule_type.row_event import EarlyRowEvent
from logic_bank.rule_type.sum import Sum
from logic_bank.util import get_child_class_name

"""
There really want to be instance methods on RuleBank, but circular imports...
FIXME design
"""


class RoleRules:
    """returns list of rules grouped by role, so logic can access related row only once
    (not once per rule)
    """

    def __init__(self):
        self._role_name = ""
        self._role_rules = []  # list of rule objects


class CopyRulesForTable(TypedDict):
    copy_rules: List[Copy]
    label: str


def copy_rules(logic_row: LogicRow) -> CopyRulesForTable:
    """dict(<role_name>, copy_rules[]
    """
    rule_bank = RuleBank()
    role_rules_list = {}  # dict of RoleRules
    if logic_row.name in rule_bank.orm_objects:
        for each_rule in rule_bank.orm_objects[logic_row.name].rules:
            if isinstance(each_rule, Copy):
                role_name = each_rule._from_parent_role
                if role_name not in role_rules_list:
                    role_rules_list[role_name] = []
                role_rules_list[role_name].append(each_rule)
    return role_rules_list

"""
AbstractRule Bank is a dict of <table><rule-list>, e.g.:

Table[Customer] rules:
  Constraint Function: None 
  Derive Customer.balance as Sum(OrderList.AmountTotal Where ShippedDate not None)
  Derive Customer.OrderCount as Count(Order Where ShippedDate not None)
Table[Order] rules:
  Derive Order.AmountTotal as Sum(OrderDetail.Amount Where None)
Table[OrderDetail] rules:
  Derive OrderDetail.Amount as Formula Function: None 
  Derive OrderDetail.UnitPrice as Copy(Product.UnitPrice)
"""


def aggregate_rules(child_logic_row: LogicRow) -> dict:
    """returns dict(<parent_role_name>, sum/count_rules[] for given child_table_name

    This requires we **invert** the RuleBank,
      to find sums that reference child_table_name, grouped by parent_role
    e.g., for child_logic_row "Order", we return
      ["Order", (Customer.balance, Customer.order_count...)
      ["Employee, (Employee.order_count)]
    e.g. LB Employee, we return
      ["On_loan_dept", (Department.OnLoanCount)
      ["Works_for_dept, (Department.WorksForCount, Department.SalaryTotal)]
    """ 
    result_role_rules_list = {}  # dict of RoleRules

    child_mapper = object_mapper(child_logic_row.row)
    rule_bank = RuleBank()
    relationships = child_mapper.relationships
    for each_relationship in relationships:  # eg, order has parents cust & emp, child orderdetail
        if each_relationship.direction == sqlalchemy.orm.interfaces.MANYTOONE:  # cust, emp
            child_role_name = each_relationship.back_populates  # eg, OrderList
            if child_role_name is None:
                child_role_name = child_mapper.class_.__name__  # default TODO design review
            parent_role_name = each_relationship.key   # eg, Customer TODO design review
            parent_class_name = each_relationship.entity.class_.__name__
            if parent_class_name in rule_bank.orm_objects:
                parent_rules = rule_bank.orm_objects[parent_class_name].rules
                for each_parent_rule in parent_rules:  # (..  bal = sum(OrderList.amount) )
                    if isinstance(each_parent_rule, (Sum, Count)):
                        if each_parent_rule._child_role_name == child_role_name:
                            if parent_role_name not in result_role_rules_list:
                                result_role_rules_list[parent_role_name] = []
                            else:
                                pass # it's already in the list (multiple aggregates for this role)
                            result_role_rules_list[parent_role_name].append(each_parent_rule)
                            each_parent_rule._parent_role_name = parent_role_name
    return result_role_rules_list


def rules_of_class(logic_row: LogicRow, a_rule_class: (Formula, Constraint, EarlyRowEvent, ParentCheck) = None) -> list:
    """withdraw rules of designated a_class
    """
    rule_bank = RuleBank()
    rules_list = []
    role_rules_list = {}  # dict of RoleRules
    if logic_row.name in rule_bank.orm_objects:
        rules_for_this_class = rule_bank.orm_objects[logic_row.name].rules
        if logic_row.name.startswith("TRANFERFUND"):
            debug = 'good breakpoint'
        for each_rule in rules_for_this_class:
            if a_rule_class is None:
                rules_list.append(each_rule)
            else:
                if isinstance(each_rule, a_rule_class):
                    rules_list.append(each_rule)
    return rules_list


def get_formula_rules(class_name: str) -> list:
    """withdraw rules of designated a_class
    """
    rule_bank = RuleBank()
    rules_list = []
    role_rules_list = {}  # dict of RoleRules
    for each_rule in rule_bank.orm_objects[class_name].rules:
        if isinstance(each_rule, Formula):
            rules_list.append(each_rule)
    return rules_list


def derivations_closed_to_callers(class_name: str) -> list:
    """ the sum, count and formula rules whose column a caller cannot alter (see listeners.ignore_client_derivations)

    A formula that reads its own column (eg, row.language or "en") takes the caller's value as input, and one with a
    when_condition leaves the column to others between its edges: both stay open.
    """
    rule_bank = RuleBank()
    if class_name not in rule_bank.orm_objects:
        return []
    closed = []
    for each_rule in rule_bank.orm_objects[class_name].rules:
        if isinstance(each_rule, Aggregate):
            closed.append(each_rule)
        elif isinstance(each_rule, Formula) and each_rule._when_condition is None:
            if not hasattr(each_rule, "_reads_itself"):
                column = re.escape(each_rule._column)
                text = re.sub(r"(Rule\.formula\(\s*)?(derive\s*=\s*[\w.]+)|Rule\.formula\(\s*[\w.]+\s*,", "", each_rule.get_rule_text())
                own = rf"\b(old_)?row\.{column}\b|\b{class_name}\.{column}\b|['\"]{column}['\"]"    # not row.product.price
                each_rule._reads_itself = re.search(own, text) is not None
            if not each_rule._reads_itself:
                closed.append(each_rule)
    return closed


def is_attr_derived(class_name: str, attr_name: str) -> bool:
    """ returns True if <class_name>.<attr_name> is derived
    """
    rule_bank = RuleBank()
    if class_name in rule_bank.orm_objects:
        for each_rule in rule_bank.orm_objects[class_name].rules:
            if isinstance(each_rule, Derivation):
                if each_rule._column == attr_name:
                    return True
    return False


def generic_rules_of_class(a_class: (Formula, Constraint, EarlyRowEvent)) -> list:
    """withdraw rules of the "*" (any) class
    """
    rule_bank = RuleBank()
    rules_list = []
    role_rules_list = {}  # dict of RoleRules
    if "*" in rule_bank.orm_objects:
        for each_rule in rule_bank.orm_objects["*"].rules:
            if isinstance(each_rule, a_class):
                rules_list.append(each_rule)
    return rules_list


def get_meta_data():
    rule_bank = RuleBank()
    return rule_bank._metadata


def get_session():
    rule_bank = RuleBank()
    return rule_bank._session


def get_referring_children(parent_logic_row: LogicRow) -> dict:
    """
    return RulesBank[class_name].referring_children (create if None)
    referring_children is <parent_role_name>, parent_attribute_list()

    returns dict{ parent_role_name : [ (child_class, child_role, parent_attr, parent_role) ] }
    """
    rule_bank = RuleBank()
    if parent_logic_row.name not in rule_bank.orm_objects:
        # parent has no rules of its own - still register it, so the loop below can find
        # the dependency on the CHILD's rules (issue #33 - cascade was silently skipped)
        rule_bank.orm_objects[parent_logic_row.name] = TableRules()
    # sigh, best to have built this in rule_bank_setup, but unable to get mapper
    # FIXME verify threadsafe
    parent_rules = rule_bank.orm_objects[parent_logic_row.name]
    result = parent_rules.referring_children
    parent_rules.referring_children = {}  # clear...?
    parent_rules.referring_children[parent_logic_row.name] = []  # accumulates across ALL relationships below -
    # must be initialized once here, NOT inside the loop (previously reset per-relationship, so a parent class
    # with 2+ ONETOMANY relationships - e.g. Department.EmployeeWorksForList + EmployeeOnLoanList - only kept
    # the LAST relationship's referring children, silently dropping cascade for the others)
    parent_mapper = object_mapper(parent_logic_row.row)
    parent_relationships = parent_mapper.relationships
    if parent_logic_row.name == "Order":
        debug = 'good breakpoint'
    for each_parent_relationship in parent_relationships:  # eg, order has parents cust & emp, child orderdetail
        if each_parent_relationship.direction == sqlalchemy.orm.interfaces.ONETOMANY:  # cust, emp
            parent_role_name = each_parent_relationship.back_populates  # eg, OrderList
            child_role_name = each_parent_relationship.key
            child_class_name = get_child_class_name(each_parent_relationship)  # eg, OrderDetail
            if child_class_name not in rule_bank.orm_objects:
                pass  # eg, banking - ALERT is child of customer, has no rules, that's ok
            else:
                child_table_rules = rule_bank.orm_objects[child_class_name].rules
                if parent_role_name is None:
                    raise Exception("Relationship is missing 'back populates' for parent: " +
                                    parent_logic_row.__str__())
                search_for_rew_parent = "row." + parent_role_name
                for each_rule in child_table_rules:
                    if isinstance(each_rule, Constraint) and getattr(each_rule, "_when_condition", None) is not None:
                        continue  # transition constraint: a parent change is not a transition of the child (1.34.09)
                    if isinstance(each_rule, (Formula, Constraint)):  # eg, OrderDetail.ShippedDate
                        rule_text = each_rule.get_rule_text()  #        eg, row.OrderHeader.ShippedDate
                        if rule_text == 'row.Order.ShippedDate':
                            debug = 'good breakpoint'
                        rule_words = rule_text.split()
                        for each_word in rule_words:
                            if each_word.startswith(search_for_rew_parent):
                                # trailing punctuation is not part of the name (eg "row.Order.ShippedDate)" at the end
                                # of a lambda, or a comma); and the role must match exactly - "row.c_orderline.x" also
                                # starts with "row.c_order". Both used to raise AttributeError on the parent's update.
                                rule_terms = each_word.rstrip("),:;]}").split(".")
                                if len(rule_terms) == 3 and rule_terms[1] == parent_role_name:  # eg, row.OrderHeader.ShippedDate
                                    # if parent_role_name not in parent_rules.referring_children:
                                    #    parent_rules.referring_children[parent_role_name] = ()
                                    parent_rules.referring_children[parent_logic_row.name].append(
                                        (child_class_name, child_role_name, rule_terms[2], parent_role_name))  # eg, OrderDetail, OrderDetailList ShippedDate
    return parent_rules.referring_children
