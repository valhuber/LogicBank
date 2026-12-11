# Rule.state (1.35.00)

A state column moved by actions, with its moves held as data. Code: `logic_bank/extensions/state.py`; API:
`Rule.state` in `logic_bank.py`; test: `examples/state_transitions`.

## Why

A status moved by buttons (submit, approve, ship) was hand-coded per project: a dict of actions, a dict of allowed
moves, an event that performed the action, constraints for "allowed move" and "allowed action". The first real build
(basic_demo_states, Dec 2026) wrote about 270 lines for two state columns, with the routing written twice.

## Model

- **Transitions are data**: (from, action, to, condition). A table (child of the state table twice), or a list.
  - from None: an initial state; action None: a direct move (the state column set without an action).
  - Several transitions for one (from, action) **route** it: the first whose condition holds, conditioned first.
  - A condition is a name; `conditions=` maps it to a lambda (row, or row and logic_row). Data names the route;
    code defines what the condition means.
- **An action is a request, not data**: a transient attribute (`fulfillment_action`), one per state column, so two
  state columns may share action names (cancel). Rule.state installs it as a `hybrid_property` (rules may name it: the
  activation check accepts `all_orm_descriptors`, which a plain property is not); its setter `flag_modified()`s the
  state column, because SQLAlchemy does not flush an object whose only change is an unmapped attribute (proven:
  a bare action is an UPDATE, the early event sees it).
- **Lifecycle of the action**: readable by the row's rules in the transaction (an action's own side effects, eg
  approve vs reject, which share from and to); cleared by an after-flush event, and on rollback (a session
  `after_soft_rollback` listener), so a rejected action is not repeated by the next commit.

## Engine notes

- Rule.state is an EarlyRowEvent: declare it before the events that read the state.
- **Re-routing**: a child inserted with the action (an Item with Submit) adjusts the parent's sum after the parent's
  early events ran, in either flush order. So while the action is pending, the rule runs on every pass of the row's
  logic, routes from the state the row had when the action was requested (`row._lb_state_origin`), and changes the
  target if the conditions now say otherwise. Edge rules (when_condition) that fired for the first target in an
  earlier pass are not undone: keep side effects in after-flush events, which see the final state.
- Not in 1.35.00: a lock ("no edits once submitted": a one-line constraint with `are_attributes_changed`, 1.34.13),
  and generated API methods per action (GenAI-Logic's concern, `customize_models.py` / admin.yaml `actions:`).
