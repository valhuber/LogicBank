# =============================================================================
# LogicBank Architecture Overview
# =============================================================================
#
# PHASE 1 — Rule Discovery (server startup, once)
#   declare_logic() executes; each Rule.* call instantiates a rule object and
#   registers it in the RuleBank (rule_bank/rule_bank.py).
#   During registration, formula/constraint lambdas are source-scanned
#   (inspect.getsource + tokenize) for row.parent.attr patterns — this builds
#   the static dependency graph used for formula execution ordering and
#   parent-change propagation.  See rule_bank/rule_bank_setup.py.
#
# PHASE 2 — Rule Execution (per SQLAlchemy before_flush, every commit)
#   exec_trans_logic/listeners.py intercepts before_flush, collects
#   SQLAlchemy's dirty/new/deleted rows, and wraps each in a LogicRow instance
#   (exec_row_logic/logic_row.py).  LogicRow.insert/update/delete each spell
#   out the explicit rule firing sequence (early_row_events → copy → formula
#   → aggregates → constraints → cascade), which may chain within the same
#   flush cycle: aggregate adjustments propagate to parents, and changed
#   parent attributes cascade synthetic updates to dependent children.
#
#   The workhorse is exec_row_logic/logic_row.py — insert/update/delete
#   methods are short, explicit, and easy to follow.
# =============================================================================

from typing import Callable, Sequence
from sqlalchemy import Column
from sqlalchemy.orm.attributes import InstrumentedAttribute
from sqlalchemy.orm import session
from logic_bank.rule_bank import rule_bank_withdraw  # reduce circular imports
import logic_bank.rule_bank.rule_bank_setup as rule_bank_setup
from logic_bank.rule_type.constraint import Constraint, CommitConstraint
from logic_bank.rule_type.copy import Copy
from logic_bank.rule_type.count import Count
from logic_bank.rule_type.formula import Formula
from logic_bank.rule_type.parent_cascade import ParentCascade, ParentCascadeAction
from logic_bank.rule_type.parent_check import ParentCheck
from logic_bank.rule_type.row_event import EarlyRowEvent, RowEvent, CommitRowEvent, AfterFlushRowEvent
from logic_bank.rule_type.sum import Sum
from logic_bank import engine_logger
import logging
from .exceptions import LBActivateException
from .rule_bank.rule_bank import RuleBank

logic_logger = logging.getLogger("logic_logger")


class LogicBank:
    """
    1. Declare rules, e.g.

        declare_logic():
            Rule.sum(derive=Order.AmountTotal, as_sum_of=OrderDetail.Amount)  # discover with code completion

    2. Activate them:

        LogicBank.activate(session=session, activator=declare_logic)  # register LogicBank listeners to SQLAlchemy

    3. Execute them:

        session.commit()  # LogicBank listeners execute rules relevant for submitted changes

    .. _Rule Summary:

   https://apilogicserver.github.io/Docs/Logic/

   https://github.com/valhuber/LogicBank/wiki/Rule-Summary

    """

    @staticmethod
    def activate(session: session, activator: callable, constraint_event: callable = None,
                 aggregate_defaults: bool = False, all_defaults: bool = False,
                 trans_update_locking: str = "ignored", log_context: callable = None):
        """

        #### Usage (e.g., als - highly recommended)

            See `api_logic_server_run -> Config/server_setup -> activate_logicbank`,\n\t\t\tafter opening database to activate logic:

            `LogicBank.activate(session=session, activator=declare_logic.declare_logic, constraint_event=constraint_handler)`

        #### Operation (file: `logic_bank.py`):

            - Calls `rule_bank_setup.setup(session)` to set up the `RuleBank` and register SQLAlchemy listeners

            - Calls your activator to load rules into `RuleBank` (not executed yet)

            - Calls `rule_bank_setup.compute_formula_execution_order()` for dependencies

            - Raises exception if cycles detected, or invalid rules per missing attr references

        #### Subsequent rule execution starts in `exec_row_logic/LogicRow.py on session.commit()`

            - `exec_trans_logic/listeners.py` handles the SQLAlchemy events (after_flush etc.) to get changed rows; for each, it calls....

            - `exec_row_logic/LogicRow.py#update()`, which executes the rule_type objects (in TableRules)

        Use constraint_event to log / change class of constraints, for example
            '''
            def constraint_handler(message: str, constraint: Constraint, logic_row: LogicRow):
                error_attrs = ""
                if constraint:
                    if constraint.error_attributes:
                        for each_error_attribute in constraint.error_attributes:
                            error_attrs = error_attrs + each_error_attribute.name + " "
                exception_message = "Custom constraint_handler for: " + message +\
                                    ", error_attributes: " + error_attrs
                logic_row.log(exception_message)
                raise MyConstraintException(exception_message)
            '''

        Arguments:
            session: SQLAlchemy session
            activator: user function that declares rules (e.g., Rule.sum... in als `logic/declare_logic.py`)
            constraint_event: optional user function called on constraint exceptions
            aggregate_defaults: on insert, set sum/counts to 0
            trans_update_locking: "ignored" (default) or "pessimistic" - pessimistic locks the
                aggregate-root parent (with_for_update) when Rule.sum/Rule.count adjusts it, closing
                a lost-update race under concurrent writers. No-op under SQLite (dialect drops the
                clause). See internal_dev/locking_strategy.md (ApiLogicServer-src) for design rationale.
            log_context: optional function, called when the logic log starts each phase of a transaction; what it
                returns is shown on the "Logic Phase:" lines, to say who or what made the transaction:
                    log_context=lambda: {"user": current_user_name()}     # a dict (shown as user=sam), or a str
                    Logic Phase:    ROW LOGIC    (session=0x1a2b, user=sam) (sqlalchemy before_flush)
                LogicBank does not know about security: it shows what the function returns. Return None or "" to
                show nothing. An exception in the function is ignored (the log line shows log_context=?), so it
                never breaks a transaction. (1.36.03)
        """
        rule_bank = rule_bank_setup.setup(session)
        rule_bank.log_context = log_context
        if constraint_event is not None:
            rule_bank.constraint_event = constraint_event
        rule_bank.aggregate_defaults = aggregate_defaults
        rule_bank.all_defaults = all_defaults
        rule_bank.trans_update_locking = trans_update_locking
        try:
            activator()  # in als, called from server_setup - this is logic/declare_logic.py#declare_logic()
        except Exception as e:
            rule_bank.invalid_rules.append(e)

        missing_attributes = rule_bank_setup.compute_formula_execution_order()
        if len(rule_bank.invalid_rules) > 0 or len(missing_attributes) > 0:
            # raise Exception(rule_bank.invalid_rules, missing_attributes)  # compare - this logs the errors
            if more_debug := False:
                for each_invalid_rule in rule_bank.invalid_rules:
                    logic_logger.info(f'Invalid Rule: {each_invalid_rule}')
                for each_missing_attribute in missing_attributes:
                    logic_logger.info(f'Missing Attribute: {each_missing_attribute}')
            raise LBActivateException(rule_bank.invalid_rules, missing_attributes)

        rules_bank = RuleBank()
        rule_count = 0
        logic_logger.debug(f'\nThe following rules have been activated')
        list_rules = rules_bank.__str__()
        loaded_rules = list(list_rules.split("\n"))
        for each_rule in loaded_rules:
            logic_logger.debug(each_rule)
            rule_count += 1

        logic_logger.info(f'\nLogic Bank Activation Complete {rule_bank_setup.__version__} - {rule_count} rules activated\n')


class Rule:
    """Invoke these functions to declare rules.

    Rules are *not* run as they are defined,
    they are run when you issue `session.commit()'.

    .. _Rule Summary:
        https://github.com/valhuber/LogicBank/wiki/Rule-Summary

    Use code completion to discover rules and their parameters.
    """

    @staticmethod
    def sum(derive: Column, as_sum_of: any, where: any = None, child_role_name: str = "", insert_parent: bool = False):
        """
        Derive parent column as sum of designated child column, optional where

        Example
            # derive the customer balance as the sum of the unshipped order amounttotals

            Rule.sum(derive=models.Customer.Balance, as_sum_of=models.Order.AmountTotal,
                where=lambda row: row.ShippedDate is None)

        Optimized to eliminate / minimize SQLs: Pruning, Adjustment Logic

        Automated dependency management: fires iff changes to pk, summed field, where

        Args:
            derive: name of parent <class.attribute> being derived
            as_sum_of: name of child <class.attribute> being summed
            child_role_name: parent's child accessor attribute (required only for disambiguation)
            where: optional where clause, designates which child rows are summed


        """
        return Sum(derive, as_sum_of, where, child_role_name, insert_parent)

    @staticmethod
    def count(derive: Column, as_count_of: object, where: any = None, child_role_name: str = "",
              insert_parent: bool = False):
        """
        Derive parent column as count of designated child rows

        Example
            # derive the customer UnPaidOrders as the count of the unshipped orders

            Rule.count(derive=models.Customer.UnPaidOrders, as_count_of=models.Order,
                   where=Lambda row: row.ShippedDate is None)

        Optimized to eliminate / minimize SQLs: Pruning, Adjustment Logic

        Args:
            derive: name of parent <class.attribute> being derived
            as_count_of: name of child <class> being counted
            child_role_name: parent's child accessor attribute (required only for disambiguation)
            where: optional where clause, designates which child rows are counted
        """
        return Count(derive, as_count_of, where, child_role_name, insert_parent)

    @staticmethod
    def constraint(validate: object,
                   calling: Callable = None,
                   as_condition: any = None,
                   error_msg: str = "(error_msg not provided)",
                   error_attributes=None,
                   name: str = None,
                   when_condition: any = None,
                   collect: bool = False):
        """
        Constraints declare condition that must be true for all commits

        Example
            # ensure the customer balance is less than or equal to the creditlimit

            Rule.constraint(validate=models.Customer,
                          as_condition=lambda row: row.Balance <= row.CreditLimit,
                          error_msg="balance ({row.Balance}) exceeds credit ({row.CreditLimit})")


        Constraint failures raise ConstraintException, e.g.:
            try:
                session.commit()
            except ConstraintException as ce:
                print("Constraint raised: " + str(ce))

        @see https://apilogicserver.github.io/Docs/Logic-Type-Constraint/

        Args:
            validate: name of mapped <class>
            calling: function, passed row, old_row, logic_row (complex constraints)
            as_condition: lambda, passed row (simple constraints). Or (row, logic_row) (1.34.13): logic_row gives old_row, is_inserted() and are_attributes_changed(),
                eg a lock: lambda row, logic_row: row.status == 'started' or not logic_row.are_attributes_changed([Order.notes])
            error_msg: string, with {row.attribute} replacements
            collect: True - a failure is recorded, not raised; after the transaction's row logic, one
                ConstraintException reports every collected failure (str(ce): one per line; ce.failures: the list).
                For validation the user fixes in one pass ("show all errors").  Default False: raise at once.
            error_attributes: list of attributes
            name: optional rule name, unique on the class (eg, "credit_limit_check"); the rule's qualified name is
                <Class>.<name>, so requirements can refer to it.  Default: the calling function's name (none for a lambda)
            when_condition: lambda, passed row - makes this a TRANSITION constraint: checked only on the change that
                makes when_condition True (it was False, or the row is new), not while it stays True.
                Passed (row, logic_row) (1.34.13), the lambda states the edge itself and is evaluated once, firing when
                True: lambda row, logic_row: logic_row.is_updated() and logic_row.old_row.status == 'review' and row.status == 'submitted'  They run after
                the row's other constraints, and a parent change does not re-check them.  Eg, a check a document must
                pass to be completed:

                    Rule.constraint(validate=Invoice, when_condition=lambda row: row.docstatus == 'CO',
                                    as_condition=lambda row: row.paymentmethod_id is not None,
                                    error_msg="a payment method is required to complete an invoice")

        """
        if error_attributes is None:
            error_attributes = []
        return Constraint(validate=validate, calling=calling, as_condition=as_condition,
                          error_attributes=error_attributes, error_msg=error_msg, name=name,
                          when_condition=when_condition, collect=collect)

    @staticmethod
    def required(on: object,
                 columns: list = None,
                 any_of: list = None,
                 when: any = None,
                 error_msg: str = None,
                 zero_is_empty: list = None,
                 name: str = None,
                 collect: bool = True):
        """
        Required columns: the row is invalid while any of them is empty (None, blank, or 0 for zero_is_empty columns).

        Example
            Rule.required(on=Party, columns=[Party.name, Party.city, Party.country])
            Rule.required(on=Party, columns=[Party.state, Party.postal_code],
                          when=lambda row: row.country in ('US', 'CA'))
            Rule.required(on=Party, any_of=[Party.fax, Party.email], when=lambda row: row.needs_contact)

        One failure per rule, naming every empty column: "Party 7: required: city, postal_code".
        Collected by default (collect=True): the transaction reports every failure at once.

        Args:
            on: mapped class
            columns: attributes that must be entered
            any_of: attributes of which at least one must be entered
            when: lambda row (or row, logic_row) - a condition, checked on every change while it is True (not a
                transition).  Eg, lambda row: row.country in ('US', 'CA'), or while Submitted: lambda row: row.status == 'Submitted'
            error_msg: optional, with {row.attr} and {missing} (the list of empty columns)
            zero_is_empty: attributes for which 0 counts as not entered
            name: optional rule name
            collect: default True (see Rule.constraint)
        """
        from logic_bank.rule_type.constraint import Required
        return Required(validate=on, columns=columns, any_of=any_of, when=when, error_msg=error_msg,
                        zero_is_empty=zero_is_empty, name=name, collect=collect)

    @staticmethod
    def commit_constraint(validate: object,
                          calling: Callable = None,
                          as_condition: any = None,
                          error_msg: str = "(error_msg not provided)",
                          error_attributes=None,
                          name: str = None):
        """
        Like Rule.constraint, but checked once per row, after this
        transaction's logic cascade has fully settled (during after_flush),
        instead of inline on every mid-cascade touch.

        Use this for min-cardinality rules (eg, "Order must have Items")
        that a normal Constraint cannot express: a Constraint on Order
        checking row.ItemCount > 0 fails on Order's own insert, before its
        Items have been added in the same transaction - Order is processed
        before its not-yet-existent children. CommitConstraint instead
        checks Order exactly once, after all of this transaction's Item
        inserts/deletes have chained their count adjustments into it.

        Example
            # ensure every Order has at least one OrderDetail
            Rule.count(derive=Order.ItemCount, as_count_of=OrderDetail)
            Rule.commit_constraint(validate=Order,
                          as_condition=lambda row: row.ItemCount > 0,
                          error_msg="Order {row.Id} must have at least one item")

        CommitConstraint failures raise ConstraintException, e.g.:
            try:
                session.commit()
            except ConstraintException as ce:
                print("Constraint raised: " + str(ce))

        Args:
            validate: name of mapped <class>
            calling: function, passed row, old_row, logic_row (complex constraints)
            as_condition: lambda, passed row (simple constraints). Or (row, logic_row) (1.34.13): logic_row gives old_row, is_inserted() and are_attributes_changed(),
                eg a lock: lambda row, logic_row: row.status == 'started' or not logic_row.are_attributes_changed([Order.notes])
            error_msg: string, with {row.attribute} replacements
            error_attributes: list of attributes

        Note: not run for rows deleted this transaction (nothing left to
        validate). Runs after the flush has been sent to the DB, so - like
        Rule.after_flush_row_event - it must not alter the row.
        """
        if error_attributes is None:
            error_attributes = []
        return CommitConstraint(validate=validate, calling=calling, as_condition=as_condition,
                                error_attributes=error_attributes, error_msg=error_msg, name=name)

    @staticmethod
    def parent_check(validate: object,
                     error_msg: str = "(error_msg not provided)",
                     enable: bool = True):
        """
        Parent Checks ensure that non-null foreign keys are present in parent class

        Example
           Rule.parent_check(validate=models.Customer, enable=True, error_msg="Missing Parent")

        Parent_check failures raise ConstraintException, e.g.:
            try:
                session.commit()
            except ConstraintException as ce:
                print("Constraint raised: " + str(ce))

        Args:
            validate: name of mapped class
            error_msg: message included in exception (can have {} syntax)
            enable: True (default) = enable, False means disable (tolerate orphans)

        Note: False not recommended - for existing databases with bad data
            Behavior is undefined for other rules (sum, count, parent references, etc)

        """
        return ParentCheck(validate=validate, error_msg=error_msg, enable=enable)

    @staticmethod
    def formula(derive: Column,
                as_exp: str = None,  # string (for very short expression)
                as_expression: Callable = None,
                calling: Callable = None,
                no_prune: bool = False,
                when_condition: Callable = None):
        """
        Formulas declare column value, based on current and parent rows

        With when_condition (1.35.02), the column is SET ON an event instead: the formula runs only on the change
        that makes when_condition True (it was False, or the row is new), and otherwise the column keeps its value.
        Use it to record what happened when something happened, in place of an event that sets one column:

            Rule.formula(derive=models.Order.date_submitted, as_expression=lambda row: datetime.now(),
                         when_condition=lambda row: row.fulfillment_action == 'submit')

        Same when_condition as Rule.constraint and the events: (row), or (row, logic_row) stating the edge itself.
        Unlike a plain formula, its value is not re-derived when its inputs change later (like Rule.copy, a snapshot).

        Example
            # Items.Amount = Quantity * UnitPrice
            Rule.formula(derive=models.OrderDetail.Amount,
                       as_expression=lambda row: row.UnitPrice * row.Quantity)

        Unlike Copy rules, Parent changes are propagated to child row(s)

        The `calling` function must return a value (else column is nullified)

        Dependency discovery (pruning, and re-derivation when a parent attribute
        changes) is based on a textual scan for `row.<attr>` / `row.<parent>.<attr>`
        in the rule's source - including `as_exp`/`as_expression`, AND the source of
        a `calling` function. If your `calling` function's actual parent access
        happens inside a helper function it calls (so no literal `row.parent.attr`
        appears in `calling`'s own source), the scan won't see it - the formula will
        be wrongly pruned on updates, and won't re-derive when the parent changes.
        Fix by adding a `# deps:` comment naming the references directly in
        `calling`'s body (comments ARE scanned):

            def _quantity(row, old_row, logic_row):
                # deps: row.order_line.quantity row.order_line.date_served
                return _derive_quantity(row, logic_row)

            Rule.formula(derive=Movement.quantity, calling=_quantity)

        See system/LogicBank-Internal-Dev/dependency-scanning.md and
        spurious-parent-dependency.md for the full mechanism and its limits.

        Args:
            derive: <class.attribute> being derived
            as_exp: string (for very short expressions - price * quantity)
            as_expression: lambda, passed row (for syntax checking)
            calling: function (for more complex formula, pass row, old_row, logic_row)
            no_prune: disable pruning (rarely used, default False)
            when_condition: lambda, (row) or (row, logic_row): set the column only on the change that makes this True
        """
        return Formula(derive=derive,
                       calling=calling, as_exp=as_exp, as_expression=as_expression,
                       no_prune=no_prune, when_condition=when_condition)

    @staticmethod
    def copy(derive: Column, from_parent: any, child_role_name: str = ""):
        """
        Copy declares child column copied from parent column

        Example
            # Store the Items.UnitPrice as a copy from Product.UnitPrice

            Rule.copy(derive=models.OrderDetail.UnitPrice, from_parent=models.Product.UnitPrice)

        Unlike formulas references, parent changes are *not* propagated to children

        Args:
            derive: <class.attribute> being copied into
            from_parent: <parent-class.attribute> source of copy
            child_role_name: child's parent accessor attribute (required only for disambiguation,
                e.g. 2+ relationships from this class to the same parent class)
        """
        return Copy(derive=derive, from_parent=from_parent, child_role_name=child_role_name)

    @staticmethod
    def early_row_event(on_class: object, calling: Callable = None, allow_event_nesting: bool = False,
                        name: str = None, when_condition: any = None):
        """
        Row Events are Python functions called *before* logic
        Possible multiple calls per transaction
        Use: computing foreign keys...

        Args:
            on_class: <class> for event
            calling: function, passed (row, old_row, logic_row)
            allow_event_nesting: if False (default), suppresses re-fire of this event
                on the same row within the same flush cycle (prevents Allocate cascade loops).
                Set True only if intentional re-firing is required.
            name: optional rule name, unique on the class; qualified name <Class>.<name>, so requirements can
                refer to it.  Default: the calling function's name.  (Same name= on all row events and constraints.)
            when_condition: optional lambda, passed row (1.34.09): call the event only on the change that makes it True
                (it was False, or the row is new), eg lambda row: row.docstatus == 'CO' for "on completion".
                Or passed (row, logic_row) (1.34.13): the lambda states the edge (eg, from one status to another), evaluated once.
        """
        return EarlyRowEvent(on_class, calling, allow_event_nesting, name=name, when_condition=when_condition)  # --> load_logic

    @staticmethod
    def state_allows(row, column: Column, action: str, session=None):
        """
        Would this action apply to this row now? (1.36.01) Returns the state the action would change it to, or None.
        Reads the same transitions, and checks the same conditions, as the column's Rule.state; changes nothing.

        For a message from another system (Kafka, a partner, an authority) that requests an action which may not apply
        (it arrived early, or twice): rejecting it would lose the message, so ask first, keep the message either way,
        and record why it was ignored. A user's button does not ask: Rule.state rejects it, with the reason.

        Example
            to_state = Rule.state_allows(order, Order.status, "ship")     # "Shipped", or None
            if to_state:
                order.status_action = "ship"
            else:
                message_row.ignored_reason = f"Order is {order.status}: ship does not apply"

        Args:
            row: the row (in a session, to read a transitions table)
            column: the state column, as declared in Rule.state
            action: the action name
            session: optional; default the row's session
        """
        from logic_bank.extensions.state import state_allows
        return state_allows(row, column, action, session)

    @staticmethod
    def state(column: Column, action: str = None, transitions=None, conditions: dict = None,
              transition_columns: dict = None, error_msg: str = None, name: str = None):
        """
        State (1.35.00): derives a state column from its old value and a requested action, and guards every
        other change to it:

            new state = the transition for (old state, action), chosen by its condition

        - an action (a button, an API call, a message) changes the state; so does setting the state directly, but
          only where a transition allows that change (action None); any other change is rejected (a constraint failure)
        - the transitions are data (a transitions table, or a list), so adding a state or a route is a row, not code
        - a new row starts in its initial state
        - the state is derived early (an early row event), so other rules read it like any derived column (eg when_condition: entered Shipped)

        @see https://apilogicserver.github.io/Docs/Sample-Basic-States/ (a worked example: tables, rows, diagram)

        Example
            Rule.state(column=models.Order.status, action="order_action",
                       transitions=models.OrderTransition,        # rows: from_state, action, to_state, condition
                       conditions={"green": lambda row: row.green_quantity > 10})

            order.order_action = 'submit'; session.commit()     # the API, a button, a message: all the same

        Args:
            column: the state column (a value, or a foreign key to a state table)
            action: name of the transient attribute that requests an action; installed on the class (a hybrid
                property whose setter marks the state column changed, so an action alone runs the rules). Rules
                may read it (row.order_action) in the same transaction; it is cleared after the flush.
            transitions: a mapped class with from / action / to / condition columns
                (from_state_id or from_state, action, to_state_id or to_state, condition), or a list of tuples
                (from, action, to[, condition]). from None: an initial state. action None: a direct change
                (the state set without an action). Several transitions for one (from, action) route the action:
                the first whose condition holds, conditioned before unconditioned.
            conditions: the routing conditions, by name: {"green": lambda row: row.green_quantity > 10}.
                A condition CHOOSES between transitions; it never changes the state by itself. With the rows
                    from     action  to         condition
                    Started  submit  Review     green
                    Started  submit  Submitted
                - submit on a Started Order: green is tested - True goes to Review, else to Submitted
                - any other action, or another state: green is not consulted
                - green_quantity passing 10 with no action: nothing happens (no automatic transition)
                It is read when the action is requested (again, if the same transaction changes what it reads,
                eg Items added with the submit). The lambda takes (row), or (row, logic_row).
            transition_columns: column names of the transitions class, when not the defaults
                ({"from": ..., "to": ..., "action": ..., "condition": ...})
            error_msg: optional message, with {row.attr} and {msg} (the rule's own message)
            name: rule name (default: <column>_state)
        """
        from logic_bank.extensions.state import State
        return State(column=column, action=action, transitions=transitions, conditions=conditions,
                     transition_columns=transition_columns, error_msg=error_msg, name=name)

    @staticmethod
    def early_row_event_all_classes(early_row_event_all_classes: Callable = None):
        """
        early event for all mapped classes, intended for time/date/user stamping, e.g.

        def handle_all(logic_row: LogicRow):
            row = logic_row.row
            if logic_row.ins_upd_dlt == "ins" and hasattr(row, "CreatedOn"):
                row.CreatedOn = datetime.datetime.now()
                logic_row.log("early_row_event_all_classes - handle_all sets 'Created_on"'')

        Rule.early_row_event_all_classes(early_row_event_all_classes=handle_all)

        Args:
            early_row_event_all_classes: function, passed (logic_row)

        """
        return rule_bank_setup.setup_early_row_event_all_classes(
            early_row_event_all_classes=early_row_event_all_classes)

    @staticmethod
    def row_event(on_class: object, calling: Callable = None, allow_event_nesting: bool = False,
                 allow_row_mutation: bool = False, name: str = None, when_condition: any = None):
        """
        Row Events are Python functions called *during* logic, after formulas/constraints
        Possible multiple calls per transaction
        Use: recursive explosions (e.g, Bill of Materials)

        This event fires AFTER the row's own Formula/Sum/Count/Constraint/CommitConstraint
        cascade has already run - there is no second pass. Activation FAILS (LBActivateException)
        if `calling`'s source appears to write `row.<attr> = ...`: that mutation would be
        persisted without being re-derived-from or re-validated. See
        system/LogicBank-Internal-Dev/commit-event-mutation-gap.md. Insert a NEW row instead
        (logic_row.insert(...) / new_logic_row().link().insert()) to get the full cascade.

        Args:
            on_class: <class> for event
            calling: function, passed (row, old_row, logic_row)
            allow_event_nesting: if False (default), suppresses re-fire on same row in same flush cycle.
            allow_row_mutation: if False (default), activation fails if `calling` appears to mutate
                `row`. Set True only if you understand the mutation bypasses rule checking.
            when_condition: optional lambda, passed row (1.34.09): call the event only on the change that makes it True
                (it was False, or the row is new), eg lambda row: row.docstatus == 'CO' for "on completion".
                Or passed (row, logic_row) (1.34.13): the lambda states the edge (eg, from one status to another), evaluated once.
        """
        return RowEvent(on_class, calling, allow_event_nesting, allow_row_mutation, name=name, when_condition=when_condition)  # --> load_logic

    @staticmethod
    def commit_row_event(on_class: object, calling: Callable = None, allow_event_nesting: bool = False,
                         allow_row_mutation: bool = False, name: str = None, when_condition: any = None):
        """
        Commit Row Events are Python functions *after* all row logic formulas/constraints

        Example
            Rule.commit_row_event(on_class=Order, calling=congratulate_sales_rep)

        1 call per row, per transaction

        Example use: send mail/message

        This event fires AFTER the row's own Formula/Sum/Count/Constraint/CommitConstraint
        cascade has already run - there is no second pass. Activation FAILS (LBActivateException)
        if `calling`'s source appears to write `row.<attr> = ...`: that mutation would be
        persisted without being re-derived-from or re-validated. See
        system/LogicBank-Internal-Dev/commit-event-mutation-gap.md. Insert a NEW row instead
        (logic_row.insert(...) / new_logic_row().link().insert()) to get the full cascade.

        Args:
            on_class: <class> for event
            calling: function, passed (row, old_row, logic_row)
            allow_event_nesting: if False (default), suppresses re-fire on same row in same flush cycle.
            allow_row_mutation: if False (default), activation fails if `calling` appears to mutate
                `row`. Set True only if you understand the mutation bypasses rule checking.
            when_condition: optional lambda, passed row (1.34.09): call the event only on the change that makes it True
                (it was False, or the row is new), eg lambda row: row.docstatus == 'CO' for "on completion".
                Or passed (row, logic_row) (1.34.13): the lambda states the edge (eg, from one status to another), evaluated once.
        """
        return CommitRowEvent(on_class, calling, allow_event_nesting, allow_row_mutation, name=name, when_condition=when_condition)  # --> load_logic

    @staticmethod
    def after_flush_row_event(on_class: object, calling: Callable = None,
                              if_condition: any = None,
                              when_condition: any = None,
                              with_args: dict = None,
                              name: str = None):
        """
        After Flush Row Events are Python functions executed *after* all row logic formulas/constraints,
        and after rows are flushed to disk.

        Unlike commit row events, such rows will reflect DBMS-generated AutoNum values.

        Updates during after_flush are undefined; use Commit Events if updates are required.

        Example
            Rule.after_flush_row_event(on_class=models.Order, calling=send_order_to_shipping)
            Send the Order to Kafka topic 'order_shipping' if the date_shipped is not None
                Rule.after_flush_row_event(on_class=Order, calling=kafka_producer.send_row_to_kafka, if_condition=lambda row: row.date_shipped is not None, with_args={"topic": "order_shipping"})

        1 call per row, per transaction

        Args:
            on_class (object): Data Model Class
            calling (Callable, optional): Event handler function passed (row, old_row, logic_row [, with_args]). Defaults to None.
            if_condition (any, optional): lambda expression - execute calling iff True. Defaults to None.
                May take (row, logic_row) (1.34.13), eg to test logic_row.are_attributes_changed([...]).
            when_condition (any, optional): lambda expression - execute calling iff was false, now True. Defaults to None.
                Passed (row, logic_row) (1.34.13), it states the edge itself and is evaluated once, firing when True.
            with_args (dict, optional): additional args (e.g., Kafka topic, email recipient, ...). Defaults to None.

        Returns:
            _type_: _description_
        """

        return AfterFlushRowEvent(on_class=on_class,
                                  calling=calling,
                                  if_condition=if_condition,
                                  when_condition=when_condition,
                                  with_args=with_args,
                                  name=name)  # --> load_logic

    '''
    disabled, per ORM support (retained in case of misunderstandings)
        @staticmethod
        def parent_cascade(validate: object,
                           error_msg: str = "(error_msg not provided)",
                           relationship: str = "*",
                           action: ParentCascadeAction = ParentCascadeAction.NULLIFY):
            """
            Parent Cascade specifies processing for child rows on parent delete

            Example
               Rule.parent_cascade(validate=Order, relationship="OrderDetailList", action=ParentCascadeAction.DELETE)

            If rule or action not specified, default is ParentCascadeAction.NULLIFY

            Parent_cascade with ParentCascadeAction.NULLIFY can raise ConstraintException, e.g.:
                try:
                    session.commit()
                except ConstraintException as ce:
                    print("Constraint raised: " + str(ce))

            """
            return ParentCascade(validate=validate, error_msg=error_msg, relationship=relationship, action=action)
    '''


class DeclareRule(Rule):
    """
    Same as Rule, but makes clear these statements *declare* rules, e.g.

        declare_logic():

            DeclareRule.sum(derive=models.Order.AmountTotal, as_sum_of=OrderDetail.Amount)

    Activate them:

        LogicBank.activate(session=session, activator=declare_logic)  # registers LogicBank listeners to SQLAlchemy

    Execute them:

        session.commit()  # LogicBank listeners execute rules relevant for submitted changes

    """
    pass
