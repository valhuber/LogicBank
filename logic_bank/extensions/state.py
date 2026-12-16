"""
Rule.state (1.35.00): derives a state column from its old value and a requested action; the transitions are data.

    Rule.state(column=models.Order.fulfillment_status, action="fulfillment_action",
               transitions=models.OrderTransition,              # or a list of (from, action, to[, condition])
               conditions={"green": lambda row: row.green_quantity > 10})

A transition is (from state, action, to state, condition):
    - from state None:  the row's initial state (an insert)
    - action None:      a change made by setting the state column directly (no action)
    - condition:        None, or a name from conditions=, the routing conditions:
                            conditions={"green": lambda row: row.green_quantity > 10}
                        A transition whose condition is "green" is taken only when that lambda is True (it takes (row),
                        or (row, logic_row)). The data names the route; the code defines what the name means.
                        A condition CHOOSES between the transitions of a requested action; it never changes the state by
                        itself (green_quantity passing 10 with no action does nothing: there are no automatic transitions).
                        Several transitions for one (from, action) ROUTE the action: the first whose condition holds,
                        conditioned transitions before an unconditioned one.

An action is requested by setting the transient attribute named by action= (eg order.fulfillment_action = 'submit').
Rule.state installs it on the class as a hybrid property whose setter marks the state column changed, so a request with
no other edits is still an UPDATE and the rules run. The action stays readable (row.fulfillment_action) by the row's
other rules in the same transaction, so an action's own side effects use it; it is cleared after the flush.

Enforced, on every write path:
    - insert: the state is an initial state (from None); if not given, it is set from the initial transition
    - action: a transition exists from the current state; the target is chosen by its conditions
    - direct change of the state column (no action): a transition from the old to the new state exists
"""

import inspect
from typing import Callable, Sequence

import sqlalchemy
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm.attributes import flag_modified

from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.rule_bank.rule_bank import RuleBank
from logic_bank.rule_type.abstractrule import eval_condition
from logic_bank.rule_type.row_event import EarlyRowEvent, AfterFlushRowEvent
from logic_bank.util import ConstraintException

_FROM = ("from_state_id", "from_state", "from_status")
_TO = ("to_state_id", "to_state", "to_status")
_ACTION = ("action", "action_name")
_CONDITION = ("condition", "condition_name")


_ACTION_ATTRIBUTES = set()          # (class, private attribute name) of every installed action attribute


def _clear_actions_on_rollback(session, previous_transaction=None):
    """ a rolled-back action is gone: clear it, or the next commit would repeat it """
    for obj in list(session.identity_map.values()):
        for cls, private in _ACTION_ATTRIBUTES:
            if isinstance(obj, cls):
                obj.__dict__.pop(private, None)
                obj.__dict__.pop("_lb_state_origin", None)


def _install_action_attribute(on_class, action: str, state_column: str):
    """ the transient action attribute: a hybrid property (so rules may name it), setter marks the state changed """
    private = f"_{action}"
    if not _ACTION_ATTRIBUTES:
        sqlalchemy.event.listen(sqlalchemy.orm.Session, "after_soft_rollback", _clear_actions_on_rollback)
    _ACTION_ATTRIBUTES.add((on_class, private))
    if action in on_class.__dict__:
        return                                              # the project defined its own (eg exposed to the API)

    def getter(self):
        return self.__dict__.get(private)

    def setter(self, value):
        self.__dict__[private] = value
        if value is not None:
            flag_modified(self, state_column)              # an action alone is an UPDATE, so the rules run

    prop = hybrid_property(getter).setter(setter)
    prop = prop.expression(lambda cls: sqlalchemy.literal(None))
    setattr(on_class, action, prop)


def state_allows(row, column, action: str, session=None):
    """ Rule.state_allows: the state the action would change row's column to now (a value, so true in an if), or None """
    rule_bank = RuleBank()
    table_rules = rule_bank.orm_objects.get(type(row).__name__)
    for rule in (table_rules.rules if table_rules else []):
        if isinstance(rule, State) and rule.state_column == column.key:
            return rule.allows(row, action, session)
    raise Exception(f"Rule.state_allows: no Rule.state is declared for {type(row).__name__}.{column.key}")


def _pick(cls, names: Sequence[str], what: str, given: str = None) -> str:
    if given:
        return given
    for each in names:
        if hasattr(cls, each):
            return each
    raise Exception(f"Rule.state: transitions class {cls.__name__} has no {what} column (one of {', '.join(names)})")


class State(EarlyRowEvent):
    """ Derives a state column from actions, checking every change against the transitions. @see module docstring """

    def __init__(self, column, action: str = None,
                 transitions=None,
                 conditions: dict = None,
                 transition_columns: dict = None,
                 error_msg: str = None,
                 name: str = None):
        on_class = column.class_
        self.state_column = column.key
        self.action = action
        self.transitions = transitions if transitions is not None else []
        self.conditions = conditions or {}
        self.error_msg = error_msg
        cols = transition_columns or {}
        if not isinstance(self.transitions, (list, tuple)):
            t = self.transitions
            self._from = _pick(t, _FROM, "from state", cols.get("from"))
            self._to = _pick(t, _TO, "to state", cols.get("to"))
            self._action = _pick(t, _ACTION, "action", cols.get("action"))
            self._condition = _pick(t, _CONDITION, "condition", cols.get("condition")) \
                if cols.get("condition") or any(hasattr(t, c) for c in _CONDITION) else None
        for (_, _, _, condition) in self._static_transitions():
            if condition and condition not in self.conditions:
                raise Exception(f"Rule.state {on_class.__name__}.{self.state_column}: condition '{condition}' "
                                f"is not in conditions=")
        if action:
            _install_action_attribute(on_class, action, self.state_column)
        super(State, self).__init__(on_class=on_class, calling=None,
                                    name=name or f"{self.state_column}_state")
        if action:
            clear = AfterFlushRowEvent(on_class=on_class, calling=self._clear_action, name=f"{self.state_column}_action_clear")
            clear._lb_internal = True                           # housekeeping: not listed in "These Rules Fired"

    def __str__(self):
        return f"State Rule {self.table}.{self.state_column}" + (f" (action: {self.action})" if self.action else "")

    # ------------------------------------------------------------------ transitions
    def _static_transitions(self) -> list:
        if isinstance(self.transitions, (list, tuple)):
            return [tuple(t) + (None,) * (4 - len(t)) for t in self.transitions]
        return []

    def _rows(self, logic_row: LogicRow) -> list:
        """ all transitions, as (from, action, to, condition) """
        if isinstance(self.transitions, (list, tuple)):
            return self._static_transitions()
        cls = self.transitions
        out = []
        with logic_row.session.no_autoflush:                    # read inside before_flush: no nested flush
            found = logic_row.session.query(cls).all()
        for t in found:
            out.append((getattr(t, self._from), getattr(t, self._action), getattr(t, self._to),
                        getattr(t, self._condition) if self._condition else None))
        return out

    def _holds(self, condition, logic_row: LogicRow) -> bool:
        if not condition:
            return True
        return bool(eval_condition(self.conditions[condition], logic_row))

    def _route(self, candidates: list, logic_row: LogicRow):
        """ the target of the first candidate whose condition holds: conditioned before unconditioned """
        ordered = [c for c in candidates if c[3]] + [c for c in candidates if not c[3]]
        for (_, _, to, condition) in ordered:
            if self._holds(condition, logic_row):
                return to, condition
        return None, None

    def allows(self, row, action: str, session=None):
        """ the state this action would change row to now, or None if it does not apply (Rule.state_allows) """
        if session is None:
            session = sqlalchemy.orm.object_session(row)
        if session is None and not isinstance(self.transitions, (list, tuple)):
            raise Exception(f"Rule.state_allows {self.table}.{self.state_column}: the row is in no session, "
                            f"so its transitions table cannot be read")
        logic_row = LogicRow(row=row, old_row=row, ins_upd_dlt="*", nest_level=0, a_session=session, row_sets=None)
        current = getattr(row, self.state_column)
        candidates = [t for t in self._rows(logic_row) if t[0] == current and t[1] == action]
        to, _ = self._route(candidates, logic_row)
        return to

    def _fail(self, logic_row: LogicRow, msg: str):
        row = logic_row.row
        if self.error_msg:
            msg = self.error_msg.format(row=row, msg=msg)
        logic_row.log(f"State Failure: {msg}")
        message = f"{self.table}: {msg}"
        rule_bank = RuleBank()
        if rule_bank.constraint_event:                     # as Rule.constraint does: the app formats the error (eg 400)
            rule_bank.constraint_event(message=message, logic_row=logic_row, constraint=self)
        raise ConstraintException(message)

    # ------------------------------------------------------------------ execution
    def execute(self, logic_row: LogicRow):
        if logic_row.is_deleted():
            return self
        row = logic_row.row
        col = self.state_column
        new = getattr(row, col)
        old = None if logic_row.is_inserted() else getattr(logic_row.old_row, col)
        action = getattr(row, self.action, None) if self.action else None
        if action:
            # route from the state the row had when the action was requested: the row's logic runs again in this flush
            # when a child adjusts it (eg an Item added with the action), and a condition may read the adjusted sum
            origins = row.__dict__.setdefault("_lb_state_origin", {})
            first = col not in origins
            if first:
                origins[col] = old
            origin = origins[col]
            candidates = [t for t in self._rows(logic_row) if t[0] == origin and t[1] == action]
            if not candidates:
                self._fail(logic_row, f"action {action} is not allowed in {col} {origin}")
            to, condition = self._route(candidates, logic_row)
            if to is None:
                self._fail(logic_row, f"action {action}: no route from {col} {origin} applies (conditions: "
                                      f"{', '.join(c[3] for c in candidates if c[3])})")
            if first and new != old and new != to:
                self._fail(logic_row, f"action {action} changes {col} to {to}, but {new} was also set")
            if first or new != to:
                setattr(row, col, to)
                logic_row.log(f"State {col}: {origin} --{action}{f' [{condition}]' if condition else ''}--> {to}"
                              + ("" if first else " (re-routed)"))
                self._fired(logic_row)
            return self
        if not self._check_and_mark_fired(logic_row):
            return self                                         # once per row per flush
        rows = self._rows(logic_row)
        if logic_row.is_inserted():
            initial = [t for t in rows if t[0] is None and t[1] is None]
            if new is None:
                to, condition = self._route(initial, logic_row)
                if to is None:
                    self._fail(logic_row, f"no initial {col} applies")
                setattr(row, col, to)
                logic_row.log(f"State {col}: initial {to}")
                self._fired(logic_row)
            elif not any(t[2] == new and self._holds(t[3], logic_row) for t in initial):
                allowed = sorted({str(t[2]) for t in initial})
                self._fail(logic_row, f"a new row starts in {col} {' or '.join(allowed) or '(none defined)'}, not {new}")
            return self
        if new != old:
            if not any(t[0] == old and t[2] == new and t[1] is None and self._holds(t[3], logic_row) for t in rows):
                actions = sorted({str(t[1]) for t in rows if t[0] == old and t[2] == new and t[1]})
                hint = f" (use the action {' or '.join(actions)})" if actions else ""
                self._fail(logic_row, f"{col} cannot change from {old} to {new}{hint}")
            logic_row.log(f"State {col}: {old} --> {new}")
            self._fired(logic_row)
        return self

    def _fired(self, logic_row: LogicRow):
        """ listed in "These Rules Fired" when it set or checked the state (1.35.03) """
        row_sets = getattr(logic_row, "row_sets", None)
        if row_sets is not None:
            row_sets.rules_fired.add(self)

    def _clear_action(self, row, old_row, logic_row):
        """ the action is a request: cleared after the flush (not through the setter, which would mark the row) """
        row.__dict__.pop(f"_{self.action}", None)
        row.__dict__.get("_lb_state_origin", {}).pop(self.state_column, None)
