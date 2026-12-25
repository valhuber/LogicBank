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

__version__ = "1.36.05" \
""  # collect=True: a failure is reported once per row and constraint, and withdrawn if a later pass satisfies it
''' notes
1.36.05 - collect=True (and Rule.required): a failure is reported once per row and constraint, with its latest message. Was: a row re-checked in the same transaction, eg as each child adjusts its count, reported the same failure again (2 children: 3 copies). Test: examples/form_validation test 9.
1.36.05 - collect=True (and Rule.required): a failure is withdrawn if the constraint passes on a later pass of the same row in the transaction. So "an Order has at least one Item" can be a Rule.constraint(collect=True) on the count: it fails when the Order is inserted, passes as the Items adjust the count, and is raised before commit events (a commit_constraint runs after them), so before an outside call made in one. Was: the first failure stood, so such a save was refused. A constraint with a when_condition that is no longer an edge on the later pass is not re-checked, so its failure stands. Test: examples/form_validation test 11.
1.36.04 - A caller cannot alter a sum, count or formula column: on an update, the value sent is ignored (no error; the logic log says "Ignored - client changes to derived attributes"), as it already was on an insert. Was: the value was stored, and later adjustments built on it, so eg setting a balance to 0 dodged a credit limit. Still open to callers: a formula that reads its own column (row.x or default), a formula with a when_condition, and Rule.copy. Code that wrote these columns directly (not through logic) before a commit must stop: change what they derive from. Test: examples/derived_unalterable.
1.36.04 - logic_row.delete(row=) in an event: runs the row's delete logic (parent sums and counts, and the rows SQLAlchemy cascades to), and deletes it. Was: ran INSERT logic, so it raised "Defaults apply only to new rows" (aggregate_defaults), or raised the parents' counts, and the row stayed. Works in row and commit events; the logic runs once. Also: deleting a parent whose passive_deletes children were loaded (or deleted with it) ran the children's delete logic twice, so their other parents' sums and counts were adjusted twice, with no error. Test: examples/event_delete.
1.36.03 - LogicBank.activate(log_context=<function>): optional; its result (a dict shown as key=value, or a str) is appended to the "Logic Phase:" lines of the logic log, eg (session=0x1a2b, at=21:48:00.123, user=sam), to say who or what made the transaction (a user, an agent, a timer run). LogicBank stays unaware of security; an exception in the function is ignored (log_context=?). The "Logic Phase:" lines also show the time (at=). Design: GenAI-Logic internal_dev/logic/process_light/process_light_design.md (A.6, step 0).
1.36.02 - fix docstring - client can update state directly.
1.36.01 - RuleExtension.copy_row now calls initialize_target(target_logic_row, source_logic_row) after the like-named copy and before the insert. It was accepted and never called. Use it for audit columns the copy cannot fill, such as the old value (source_logic_row.old_row). Test: examples/form_validation test 8. Also Rule.state_allows(row, column, action): the state an action would change the row to now, or None (same transitions and conditions as Rule.state; changes nothing), for messages that must be kept when their action does not apply. Test: examples/state_transitions.
1.36.00 - Form validation helpers, for the patterns every legacy form system has (a modernization trial wrote a 1,100-line validation service for them): (1) Rule.required(on=, columns=, any_of=, when=, zero_is_empty=): required columns, one failure per rule naming every empty column, conditional (when, a plain condition checked on every change while True, unlike a constraint's when_condition) and at-least-one-of (any_of); a Constraint subclass. (2) collect=True on Rule.constraint (the default for Rule.required): a failure is recorded, and after the transaction's row logic one ConstraintException reports them all (str: one per line; .failures: class, key, constraint, message), before commit logic and after-flush events; the constraint_event is called once, with the joined message. Default unchanged (raise at once). (3) LogicRow.keep_old_if_empty(attrs, zero_is_empty=) and RuleExtension.keep_old_if_empty(on=, columns=, zero_is_empty=): on update, an empty incoming value keeps the stored one (an early row event, so other rules see it). LogicRow.missing(attrs) returns the empty ones. Design: GenAI-Logic internal_dev/logic/form_validation/form_validation_design.md. Test: examples/form_validation. Also a fix: a formula written as an f-string (as_expression=lambda row: f"at {row.x}") was never re-run on update, because the dependency scan did not see row.x inside the braces, so the formula was always pruned; now it does (and a row. token keeps only its attribute chain, so f"{row.name}:" is row.name). examples/form_validation test 2 fails without it.
1.35.03 - Rule.state is listed in "These Rules Fired" (State Rule Order.fulfillment_status) when it sets or checks the state; its action clean-up event (an internal after-flush event) is no longer listed. Test: examples/state_transitions, test_state_rule_listed_as_fired.
1.35.02 - Rule.formula(when_condition=): the column is SET ON an event: the formula runs only on the change that makes when_condition True (False before, or a new row), else the column keeps its value. Same when_condition as constraints and events, (row) or (row, logic_row). Replaces an event that only sets one column (stamp the submit date, record the approver), so the column is named on the rule (derive=), shows as derived, and a second rule deriving it is a Duplicate Derivation. Not pruned by its dependencies (the condition decides). Asked for in GenAI-Logic basic_demo_states (Dec 2026): 'I see event, I say oh no; formulas: you see it, you are done'. Test: examples/formula_when.
1.35.01 - Rule.state: a failure (action not allowed, no route, direct move with no transition) now calls the constraint_event registered in LogicBank.activate, as Rule.constraint does, then raises ConstraintException. Was: raised only, so GenAI-Logic, whose constraint_event turns a failure into a 400 with the message, returned a 500. Found in GenAI-Logic basic_demo_states (Dec 2026). Test: examples/state_transitions test_failure_calls_constraint_event. Wording: the docstring leads with the effect (derives the state column from its old value and the action), and says transition, not move; the message for a direct change with no transition is now 'cannot change from X to Y' (was 'cannot move').
1.35.00 - Rule.state: a state column moved by actions, its moves held as data (a transitions table, child of the state table twice, or a list of (from, action, to[, condition])). The action is a transient attribute Rule.state installs (a hybrid property whose setter flag_modified()s the state column, so an action alone is an UPDATE and the rules run); rules may read it in the transaction; it is cleared after the flush, and on rollback. Enforced on every path: a new row starts in an initial state (from None), set if not given; an action needs a transition from the current state, and is routed by named conditions (conditioned before unconditioned); a direct change of the state column needs a transition with no action. A pending action is re-routed when the row's logic runs again in the flush (a child added with the action adjusts a sum the condition reads). Test: examples/state_transitions.
1.34.13 - condition lambdas may take (row, logic_row) as well as (row): Rule.constraint as_condition and when_condition, the when_condition of early_row_event, row_event and commit_row_event, and after_flush_row_event's if_condition and when_condition. logic_row gives the lambda old_row, is_inserted() / is_updated() / is_deleted() and are_attributes_changed(), so a check on how the row changed (a lock: `row.status == 'started' or not logic_row.are_attributes_changed([Order.notes])`) is a one-line lambda instead of a calling= function. when_condition(row, logic_row) states the edge itself (`logic_row.is_updated() and logic_row.old_row.status == 'review' and row.status == 'submitted'`), so it is evaluated once and fires when True; when_condition(row) is unchanged (evaluated on old_row and row, fires on False to True). The form is chosen by the lambda's number of required parameters. old_row references are not dependencies (the scanner registers only row. tokens). Motivated by state transitions (GenAI-Logic basic_demo_states, Dec 2026), where five calling= functions existed only to reach old_row. Test: examples/condition_logic_row.
1.34.12 - Issue #41: server defaults: a default written as SQL text with quotes (text("'Started'"), which sqlacodegen / rebuild-from-database generates from `TEXT DEFAULT 'Started'`) is applied to a new row as Started, not as "'Started'" with its quotes; '' inside is one quote, and a quoted number ('5') is converted rather than skipped. Was: rules testing the default (status == 'Started') failed on every insert, and stored values carried the quotes. Found in a GenAI-Logic build (basic_demo_states, Dec 2026), which had worked around it with insert events. Fix: LogicRow.unquote_sql_literal, used by get_default_for_type. Test: examples/server_default_quoted.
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
