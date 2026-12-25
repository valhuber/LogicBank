import inspect
from typing import Callable, Sequence

from sqlalchemy.orm.attributes import InstrumentedAttribute

import logic_bank.exec_row_logic.logic_row as LogicRow

from logic_bank.rule_bank.rule_bank import RuleBank
from logic_bank.rule_type.abstractrule import AbstractRule, eval_condition, is_edge
from logic_bank.util import ConstraintException


class AbstractConstraint(AbstractRule):
    """
    Shared implementation for Constraint (checked per-row, mid-cascade,
    during before_flush) and CommitConstraint (checked once, after the
    transaction's cascade has settled, during after_flush).

    Subclasses differ only in *when* execute() is invoked (see
    exec_row_logic/logic_row.py's _constraints() vs. exec_trans_logic/
    listeners.py's after_flush) - the validate/error_msg/calling/
    as_condition shape and evaluation logic are identical.
    """

    _function = None

    def __init__(self, validate: object,
                 error_msg: str,
                 calling: Callable = None,
                 as_condition: object = None,  # str or lambda boolean expression
                 error_attributes: Sequence[InstrumentedAttribute] = None,
                 name: str = None,
                 when_condition: Callable = None,
                 collect: bool = False):
        super(AbstractConstraint, self).__init__(validate)
        self._collect = collect  # record the failure, raise once after row logic with all of them (listeners.before_flush)
        self._set_name(name, calling)
        # self.table = validate  # setter finds object
        self._error_msg = error_msg
        self._as_condition = as_condition
        self._calling = calling
        self._when_condition = when_condition  # transition constraint: checked only when this was False (or new), now True
        self.error_attributes = error_attributes
        if calling is None and as_condition is None:
            msg = str(type(self).__name__) + " " + str(self) + " requires calling or as_expression"
            ll = RuleBank()
            if ll.constraint_event:
                ll.constraint_event(message=msg, logic_row=None, constraint=None)
            raise ConstraintException(msg)
        if calling is not None and as_condition is not None:
            msg = str(type(self).__name__) + " " + str(self) + " either calling or as_expression"
            ll = RuleBank()
            if ll.constraint_event:
                ll.constraint_event(message=msg, logic_row=None, constraint=None)
            raise ConstraintException(msg)
        if calling is not None:
            self._function = calling
        elif isinstance(as_condition, str):
            self._as_condition = lambda row: eval(as_condition)
        ll = RuleBank()
        ll.deposit_rule(self)

    def __str__(self):
        if self.get_name() is not None:  # eg, "Constraint Customer.credit_limit_check" - the name, in logs and reports
            function = f"Function: {self._function.__name__} " if self._function is not None else ""
            return f'{type(self).__name__} {self.get_name()} {function}'
        return f'{type(self).__name__} Function: {str(self._function)} '

    def get_referenced_attributes(self) -> list[str]:
        referenced_attributes = list()
        rule_text = self.get_rule_text()
        if 'row.CreditLimit)' in rule_text:
            pass  # good breakpoint
        self.parse_dependencies(rule_text)
        for each_attribute in self._dependencies:
            referenced_attributes.append(f'{self.table}.{each_attribute}: constraint')
        return referenced_attributes

    def get_rule_text(self):
        text = self._as_condition
        if self._function is not None:
            text = inspect.getsource(self._function)
        if not isinstance(text, str):
            text = inspect.getsource(text)  # lambda
        if self._when_condition is not None and not isinstance(self._when_condition, str):
            when_text = inspect.getsource(self._when_condition)
            if when_text not in text:  # eg, a when_condition variable declared on its own line
                text = when_text + "\n" + text
        return text

    def is_transition(self, logic_row: LogicRow) -> bool:
        """True if this constraint applies to this change: no when_condition, or it was False (or the row is new)
        and is True now. A transition constraint ("on completion, the invoice has a payment method") is checked
        only on the change that makes when_condition true, not on later changes of a row for which it stays true."""
        return is_edge(self._when_condition, logic_row)

    def execute(self, logic_row: LogicRow):
        # logic_row.log(f'Constraint BEGIN {str(self)} on {str(logic_row)}')
        if not self.is_transition(logic_row):
            return
        if self._function is not None:
            value = self._function(row=logic_row.row, old_row=logic_row.old_row, logic_row=logic_row)
        else:
            value = eval_condition(self._as_condition, logic_row)  # (row) or (row, logic_row): 1.34.13

        if value:
            self._withdraw(logic_row)
        elif not value:
            AbstractRule.execute(self, logic_row)
            row = logic_row.row
            msg = eval(f'f"""{self._error_msg}"""')
            self._fail(logic_row, msg)
        else:
            raise RuntimeError(f'{type(self).__name__} did not return boolean: {str(self)}')
        logic_row.log_engine(f'{type(self).__name__} END {str(self)} on {str(logic_row)}')


    def _withdraw(self, logic_row: LogicRow):
        """ passed: withdraw the failure collected on an earlier pass of this row (eg, an Order checked before its Items) """
        if self._collect and logic_row.row_sets is not None:
            failures = logic_row.row_sets.constraint_failures
            for i, each in enumerate(failures):
                if each["rule"] is self and each["logic_row"].row is logic_row.row:
                    logic_row.log(f'{type(self).__name__} Failure withdrawn: {each["message"]}')
                    del failures[i]
                    return

    def _fail(self, logic_row: LogicRow, msg: str):
        """ a failure: collected (collect=True: recorded, raised once after row logic), or raised now """
        named = f" ({self.get_name()})" if self.get_name() is not None else ""
        if self._collect and logic_row.row_sets is not None:
            logic_row.log(f'{type(self).__name__} Failure (collected){named}: {msg}')
            failure = {"class": logic_row.name, "key": _row_key(logic_row), "constraint": self.get_name(), "message": msg,
                       "error_attributes": [getattr(a, "key", str(a)) for a in (self.error_attributes or [])],
                       "logic_row": logic_row, "rule": self}
            failures = logic_row.row_sets.constraint_failures
            for i, each in enumerate(failures):  # re-checked (eg, a child adjusted this row): keep the latest message
                if each["rule"] is self and each["logic_row"].row is logic_row.row:
                    failures[i] = failure
                    return
            failures.append(failure)
            return
        logic_row.log(f'{type(self).__name__} Failure{named}: {msg}')
        logic_row.row_sets.print_used()
        ll = RuleBank()
        if ll.constraint_event:
            ll.constraint_event(message=msg, logic_row=logic_row, constraint=self)
        raise ConstraintException(msg)


def _row_key(logic_row: LogicRow):
    try:
        from sqlalchemy import inspect as sa_inspect
        identity = sa_inspect(logic_row.row).identity
        return identity[0] if identity and len(identity) == 1 else identity
    except Exception:
        return None


def raise_collected_failures(row_sets) -> None:
    """ end of row logic (listeners.before_flush): raise one ConstraintException with every collected failure """
    failures = getattr(row_sets, "constraint_failures", None)
    if not failures:
        return
    msg = "\n".join(f["message"] for f in failures)
    first = failures[0]["logic_row"]
    first.log(f'Constraint Failures (collected): {len(failures)}')
    for each in failures:
        each.pop("logic_row", None)
        each.pop("rule", None)
    row_sets.constraint_failures = []
    row_sets.print_used()      # These Rules Fired: the collected constraints are listed, as a raised one is
    ll = RuleBank()
    if ll.constraint_event:
        ll.constraint_event(message=msg, logic_row=first, constraint=None)
    raise ConstraintException(msg, failures=failures)


def is_empty(value, zero_is_empty: bool = False) -> bool:
    """ None, a blank (or whitespace) string, and - if zero_is_empty - 0 """
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if zero_is_empty and not isinstance(value, bool):
        try:
            return value == 0
        except Exception:
            return False
    return False


class Constraint(AbstractConstraint):
    """
    Checked per-row, inline, during before_flush's row cascade (see
    exec_row_logic/logic_row.py's _constraints(), called from insert/
    update/delete). Runs every time the row is touched this transaction,
    including mid-cascade - so it cannot express a min-cardinality rule
    like "Order must have Items": the Order's own insert is processed
    before its Items exist, so the check fails on a state that was never
    meant to be final. Use CommitConstraint for that case.
    """
    pass


class CommitConstraint(AbstractConstraint):
    """
    Checked once per touched row, after this transaction's cascade has
    fully settled (exec_trans_logic/listeners.py's after_flush) - unlike
    Constraint, it is not re-run on every mid-cascade touch, so it can
    express min-cardinality rules like "Order must have Items" that are
    only meaningful once all of a transaction's inserts/deletes are done.

    Example
        # ensure every Order has at least one OrderDetail
        Rule.count(derive=Order.ItemCount, as_count_of=OrderDetail)
        Rule.commit_constraint(validate=Order,
                        as_condition=lambda row: row.ItemCount > 0,
                        error_msg="Order {row.Id} must have at least one item")

    Not run for rows deleted this transaction (nothing left to validate).
    Runs after the flush has been sent to the DB, so - like
    AfterFlushRowEvent - it must not alter the row; it's a read-only check.
    """
    pass


class Required(Constraint):
    """
    Required columns: a constraint that names every empty column (None, blank, and for zero_is_empty columns 0).
    any_of: at least one of these columns is entered.  when: a condition (row, or row and logic_row), checked on every
    change while it is True - "state is required when the country is US", "while Submitted".  Not a transition.
    Collected by default: on Submit, the user gets every missing field at once.  See Rule.required.
    """

    def __init__(self, validate: object, columns: Sequence[InstrumentedAttribute] = None,
                 any_of: Sequence[InstrumentedAttribute] = None, when: Callable = None,
                 error_msg: str = None, zero_is_empty: Sequence[InstrumentedAttribute] = None,
                 name: str = None, collect: bool = True):
        if not columns and not any_of:
            raise ConstraintException(f"Rule.required on {validate}: columns or any_of is required")
        self._columns = list(columns or [])
        self._any_of = list(any_of or [])
        self._zero_is_empty = {getattr(c, "key", c) for c in (zero_is_empty or [])}
        self._required_msg = error_msg
        self._when = when
        super(Required, self).__init__(validate=validate, error_msg=error_msg or "", as_condition=lambda row: True,
                                       error_attributes=self._columns + self._any_of, name=name, collect=collect)

    def __str__(self):
        cols = ", ".join(c.key for c in self._columns)
        any_of = (" any of " + ", ".join(c.key for c in self._any_of)) if self._any_of else ""
        return f'Required {self.get_name() + " " if self.get_name() else ""}{cols}{any_of}'

    def get_rule_text(self):
        text = " ".join(f"row.{c.key}" for c in self._columns + self._any_of)
        if self._when is not None and not isinstance(self._when, str):
            text = inspect.getsource(self._when) + "\n" + text
        return text

    def missing(self, logic_row: LogicRow) -> list:
        """ the names of the empty required columns; for any_of, "a or b" when all of them are empty """
        out = [c.key for c in self._columns
               if is_empty(getattr(logic_row.row, c.key), c.key in self._zero_is_empty)]
        if self._any_of and all(is_empty(getattr(logic_row.row, c.key), c.key in self._zero_is_empty)
                                for c in self._any_of):
            out.append(" or ".join(c.key for c in self._any_of))
        return out

    def execute(self, logic_row: LogicRow):
        if logic_row.ins_upd_dlt == "dlt":
            return
        if self._when is not None and not eval_condition(self._when, logic_row):
            self._withdraw(logic_row)
            return
        missing = self.missing(logic_row)
        if not missing:
            self._withdraw(logic_row)
            return
        AbstractRule.execute(self, logic_row)
        row = logic_row.row
        if self._required_msg:
            msg = eval(f'f"""{self._required_msg}"""')  # {row.x} and {missing}
        else:
            key = _row_key(logic_row)
            msg = f"{logic_row.name}{'' if key is None else ' ' + str(key)}: required: {', '.join(missing)}"
        self._fail(logic_row, msg)
