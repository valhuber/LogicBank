from collections.abc import Set
from datetime import datetime
from typing import List

from sqlalchemy import event, MetaData
from sqlalchemy.engine import Engine
from sqlalchemy import inspect

from logic_bank.rule_bank.rule_bank import RuleBank
from logic_bank.rule_bank import rule_bank_withdraw
from logic_bank.exec_trans_logic.listeners import before_flush, before_commit, after_flush, after_soft_rollback
from logic_bank.rule_type import abstractrule
from logic_bank.exceptions import LBCircularDependencyException
from sqlalchemy.orm import session
from sqlalchemy.orm import mapper
import logging

__version__ = "1.34.11" \
""  # parent cascade re-chains its own adjusted aggregates (#40)
''' notes
1.34.11 - Issue #40: when a client changes a parent attribute that child formulas read (Item.amount reads row.order.discount), the cascade adjusts the parent's sum or count, and the rules that depend on it now run: the parent's formulas and constraints, and the grandparent's sums and counts. Was: the adjustment's chaining was deferred to the parent's own pass, which was already past them, so stale values were committed with no error (and a constraint on the sum was not checked). Fix: LogicRow.update() marks the row processed before the cascade, not after. Reported, with cause and fix, by cqrendo. Test: examples/parent_cascade_rechain; test_upd_order_reuse still passes (12 of 12 runs).
1.34.10 - Allocate when the allocation is two rows (eg a payment line, and a detail under it pointing to the installment): the allocation row is linked to the recipient only when it has a relationship to the recipient's class; otherwise the allocator links it, and an allocator with 3 parameters receives the recipient. Allocate takes name=; an allocation row the allocator does not insert is discarded (it was saved empty); Allocate does not run for a provider being deleted (early events also run on delete, so it allocated a deleted payment). Rule.sum / Rule.count: an explicit child_role_name may be the parent's collection name or the child's relationship name (as Rule.copy takes); was: the child's name was stored as given, never matched, and the aggregate was silently never adjusted. An unknown name now fails activation. Tests: examples/allocate_two_rows, examples/multi_relns/tests/test_child_role_name_forms.py.
1.34.09 - transition constraints: Rule.constraint(when_condition=lambda row: ...) is checked only on the change that makes when_condition True (it was False, or the row is new), not while it stays True - eg the checks a document must pass to be completed. Same semantics as after_flush_row_event's when_condition. A row's transition constraints run after its other constraints (each group in declaration order), and a parent change does not re-check them on its children. Also when_condition on early_row_event, row_event and commit_row_event (eg, lock a document on completion). Fix: after a rollback (eg, a constraint failure), the next commit of the same row instance skipped its events ("Event nesting suppressed"): the nesting guard is now cleared on rollback. Test: examples/transition_constraint.
1.34.08 - parent-to-child cascade: a child formula's reference row.<role>.<attr> is matched on the exact role name (row.c_orderline.x also started with row.c_order, so an update of the c_order parent read a nonexistent attribute), and trailing punctuation is dropped ("row.Order.ShippedDate)" at the end of a lambda). Both raised AttributeError on the parent's update. Unchanged: a reference inside a call, eg D(row.Order.Amount), is still not cascaded - changing that would change existing apps (examples/payment_allocation relies on it), so it is a separate decision.
1.34.07 - insert_parent (and parent lookup generally) when the relationship joins on columns that are not the parent's primary key - eg a summary keyed by an application-generated id and identified by a unique natural key (eg an order tax summary: id order_tax_id, unique (order_id, tax_id)), the relationship declared in the model on the natural key. The parent is found by those columns (a parent inserted earlier in the transaction, else a query); the new parent's id comes from its column default. Was: session.get() raised "Incorrect number of values in identifier". Test: examples/insert_parent_unique_key.
1.34.06 - rule names: optional name= on Rule.constraint, commit_constraint and the four row events (default: the calling function's name; none for a lambda); derivations are named by their column. rule.get_name() returns <Table>.<name>. A duplicate declared name on one table fails activation. The name shows in the logic log: "Constraint Customer.credit_limit_check" in Rules Used, "Constraint Failure (Customer.credit_limit_check): ...", and a declared event name after "RowEvent Order.fn()". Test: examples/rule_names.
1.34.05 - insert_parent: reuse a parent inserted earlier in the same transaction (was: UNIQUE constraint failed); create a missing parent on reparent without a parent_check rule (was: Missing Adopting Parent)
1.34.04 - SQLAlchemy compatibility updates
1.34.03 - addressed issues 36-39
1.34.02 - addressed issues 32-35
1.34.01 - addressed issues 27-31
1.34.00 - fixed bug in auto_ins for composite keys (new test)
1.33.00 - add trans_update_locking (ignored/pessimistic) to LogicBank.activate() - closes lost-update race on cascaded Rule.sum/Rule.count parent adjustments under concurrent writers; see internal_dev/locking_strategy.md (ApiLogicServer-src)
'''

logic_logger = logging.getLogger("logic_logger")

def setup(a_session: session):
    """
    Create the RuleBank

    Register before_flush listeners

    """
    rules_bank = RuleBank()
    rules_bank._session = a_session
    event.listen(a_session, "before_flush", before_flush)
    event.listen(a_session, "before_commit", before_commit)
    event.listen(a_session, "after_flush", after_flush)
    event.listen(a_session, "after_soft_rollback", after_soft_rollback)

    rules_bank.orm_objects = {}
    rules_bank.invalid_rules = []
    rules_bank._at = datetime.now()
    return rules_bank

def setup_early_row_event_all_classes(early_row_event_all_classes: callable):
    ll = RuleBank()
    ll._early_row_event_all_classes = early_row_event_all_classes


def set_referring_children(rule, dependency: list):
    pass

def find_referenced_attributes(rules_bank: RuleBank) -> list[str]:
    """ for each class, find it's rules, and union all rules get_referenced_attributes)() """
    all_referenced_attributes = list()
    all_rules = rules_bank.get_all_rules()
    for each_rule in all_rules:
        debug_rule = str(each_rule)
        if 'parent copy' in debug_rule:
            good_breakpoint = True
        referenced_attributes = each_rule.get_referenced_attributes()
        all_referenced_attributes.extend( referenced_attributes )
    return all_referenced_attributes

def find_missing_attributes(all_attributes: list[str], rules_bank: RuleBank) -> list[str]:
    """find attrs in all_attributes that are not in the ORM

    Args:
        all_attributes (list[str]): eg, 'RecastSet.analysisYear: constraint'
        rules_bank (RuleBank): system object

    Returns:
        list[str]: entries in all_attributes that are not in the ORM
    """
    missing_attributes = list()
    mapper_dict : dict[str, mapper] = None  # class_name -> mapper
    for each_attribute in all_attributes:
        if 'RecastSet.analysisYear' in each_attribute:
            good_breakpoint = True
        class_and_attr = each_attribute.split(':')[0]
        if len(class_and_attr.split('.')) > 2:
            pass  # FIXME - parent reference, need to decode the role name --> table name
        if len(class_and_attr.split('.')) < 2:
            missing_attributes.append(each_attribute)
            continue
        class_name = class_and_attr.split('.')[0]
        attr_name = class_and_attr.split('.')[1]
        if attr_name in ['unit_price', 'order_count']:
            good_breakpoint = True
        each_mapper = rules_bank.get_mapper_for_class_name(class_name)
        if each_mapper is None:
            missing_attributes.append(each_attribute)
            continue
        if old_code := False:
            if mapper_dict is None:
                ''' beware - very subtle case
                    referenced attrs may not have rules, so no entry in rules_bank.orm_objects
                    so, we have a use SQLAlchemy meta... to get the mapper
                        from first each_attribute
                        key assumption is 1st each_attribute (rule) will be for a class *with rules*
                '''
                mapper_dict = {}
                table_rules = rules_bank.orm_objects[class_name]  # key assumption, above
                decl_meta = table_rules._decl_meta
                mappers = decl_meta.registry.mappers
                for each_mapper in mappers:
                    each_class_name = each_mapper.class_.__name__
                    if each_class_name not in mapper_dict:
                        mapper_dict[each_class_name] = each_mapper
            if class_name not in mapper_dict:
                missing_attributes.append(each_attribute)
                continue
        if 'analysisYear' in each_attribute:
            good_breakpoint = True
        if attr_name not in each_mapper.all_orm_descriptors:
            missing_attributes.append(each_attribute)
    pass
    return missing_attributes


def compute_formula_execution_order_for_class(class_name: str):
    """
    compute formula._exec_order per formula._dependencies... raise excp if cycle
    """
    formula_list = rule_bank_withdraw.get_formula_rules(class_name)
    formula_list_dict = {}
    for each_formula in formula_list:
        formula_list_dict[each_formula._column] = each_formula
    exec_order = 0
    blocked = False
    while not blocked and exec_order < len(formula_list):
        blocked = True  # run thru formulas mult times, delete when dependencies cleared, verify all deleted
        for each_formula_name in formula_list_dict:
            each_formula = formula_list_dict[each_formula_name]
            refers_to = ""
            if each_formula._exec_order == -1:
                for each_referenced_col_name in each_formula._dependencies:
                    if each_referenced_col_name in formula_list_dict:
                        referenced_formula = formula_list_dict[each_referenced_col_name]
                        if referenced_formula._exec_order == -1:  # ref'd col done?
                            if each_referenced_col_name != each_formula_name:
                                refers_to = referenced_formula._column
                                break  # can't do me yet - ref'd col may also have rules but not yet loaded
                if refers_to == "":  # success.. this formula runs at _exec_order
                    exec_order += 1
                    each_formula._exec_order = exec_order
                    blocked = False
        if blocked:
            cycles = ""
            cycle_count = 0
            for each_formula_name in formula_list_dict:
                each_formula = formula_list_dict[each_formula_name]
                if each_formula._exec_order == -1:
                    if cycle_count > 0:
                        cycles += ", "
                    cycle_count += 1
                    cycles += each_formula._column
            for each_formula in formula_list:  # TODO can there be >1 formula, etc...
                logic_logger.warning(f"Circular dependencies in {class_name} formula: {each_formula.get_rule_text()}")
            raise LBCircularDependencyException("Mapped Class[" + class_name + "] blocked by circular dependencies:" + cycles, formula_list)


def compute_formula_execution_order() -> list[str]:
    """ Determine formula execution order based on "row.xx" references (dependencies).

    Returns:
        list[str]: list of attributes that are missing, have cyclic dependencies, or other issues  (not excp)
    """
    global version
    rules_bank = RuleBank()

    for each_key in rules_bank.orm_objects:
        compute_formula_execution_order_for_class(class_name=each_key)  # might raise excp

    all_referenced_attributes = find_referenced_attributes(rules_bank)  # now consider other rule attr references
    if do_print_attribute := True:
        logic_logger.debug(f'\nThe following attributes have been referenced\n')
        for each_attribute in all_referenced_attributes:
            logic_logger.debug(f'..{each_attribute}')
    missing_attributes = find_missing_attributes(all_attributes=all_referenced_attributes, rules_bank=rules_bank)
    if len(missing_attributes) > 0:
        pass # raise Exception("Missing attributes:" + str(missing_attributes))
    return missing_attributes  # string array of missing attrs, hopefully empty
