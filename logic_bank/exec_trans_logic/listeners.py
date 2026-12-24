import datetime
from sqlalchemy import inspect
from sqlalchemy.orm import session
from sqlalchemy.orm.attributes import set_committed_value
import logic_bank
from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.exec_trans_logic.row_sets import RowSets
from logic_bank.rule_bank import rule_bank_withdraw
from logic_bank.rule_type.row_event import CommitRowEvent, AfterFlushRowEvent
from logic_bank.rule_type.constraint import CommitConstraint
from logic_bank.util import get_old_row, prt


def session_info(a_session: session) -> str:
    """ "session=0x..", plus the caller's log_context if any (LogicBank.activate, 1.36.03): who made the transaction """
    result = f'session={str(hex(id(a_session)))}, at={datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]}'
    from logic_bank.rule_bank.rule_bank import RuleBank
    log_context = RuleBank().log_context
    if log_context is not None:
        try:
            context = log_context()
            if isinstance(context, dict):
                context = ", ".join(f"{key}={value}" for key, value in context.items() if value is not None)
            if context:
                result += f', {context}'
        except Exception:
            result += ', log_context=?'     # never break a transaction for a log line
    return result


def ignore_client_derivations(a_row, a_session: session, row_sets: RowSets):
    """
    A caller cannot alter a sum, count or formula: put back the old value, and log it (no error, as for inserts). 1.36.04.

    Runs before any logic, while the only changes are the caller's: once rules run, a changed sum is an adjustment.
    Not ignored: a formula that reads its own column, or has a when_condition; and Rule.copy (eg, edit a copied address).
    """
    state = inspect(a_row)
    rules = rule_bank_withdraw.derivations_closed_to_callers(type(a_row).__name__)
    ignored = []
    for each_rule in rules:
        if each_rule._column not in state.mapper.column_attrs:
            continue                            # eg, a hybrid property: nothing stored
        history = state.attrs[each_rule._column].history
        if not history.added:
            continue
        if history.deleted:
            old_value = history.deleted[0]
        else:                                   # set on an expired row: SQLAlchemy has no old value, so read it
            columns = state.mapper.primary_key
            with a_session.no_autoflush:
                old_value = a_session.query(getattr(type(a_row), each_rule._column)).filter(
                    *[column == value for column, value in zip(columns, state.identity)]).scalar()
        client_value = history.added[0]
        if client_value != old_value:
            set_committed_value(a_row, each_rule._column, old_value)
            ignored.append(f'{each_rule._column} [{client_value}, kept {old_value}]')
    if ignored:
        logic_row = LogicRow(row=a_row, old_row=get_old_row(a_row, a_session), ins_upd_dlt="upd",
                             nest_level=0, a_session=a_session, row_sets=row_sets)
        logic_row.log(f'Ignored - client changes to derived attributes: {", ".join(ignored)}')


def before_commit(a_session: session):
    """
    Unused
        * not called for auto-commit transactions
        * called prior to before_flush
    """
    # logic_bank.logic_logger.debug(f'\nLogic Phase:\t\tBEFORE COMMIT({session_info(a_session)})          \t\t\t\t\t\t')


def after_soft_rollback(a_session: session, previous_transaction):
    """
    Clear the RowEvent nesting guard (row_event.py, _lb_fired_events) on the session's rows after a rollback.

    after_flush clears it, but a failed flush (eg, a constraint) never reaches after_flush: the guard stayed on the
    row, and the next commit of the same row instance silently skipped its events ("Event nesting suppressed").
    1.34.09.
    """
    for each_row in list(a_session.identity_map.values()) + list(a_session.new):
        if hasattr(each_row, '_lb_fired_events'):
            del each_row._lb_fired_events


def before_flush(a_session: session, a_flush_context, an_instances):
    """
    Logic Execution processes LogicRows: row and old_row

    Note old_row is critical for:
        * user logic (did the value change?  by how much?)
        * performance / pruning (skip rules iff no dependent values change)
        * performance / optimization (1 row adjustments, not expensive select sum/count)
    """

    """
    Logic Phase
    """
    updates = 0
    inserts = 0
    deletes = 0
    if 'processed_rows' in a_session.info:
        logic_bank.logic_logger.debug(f'Logic Phase:\t\tROW LOGIC IGNORE RE-RAISE({session_info(a_session)}) (sqlalchemy before_flush)\t\t\t')
        a_session.info.pop('processed_rows')
        a_session.info.pop('row_sets')
        # return
    
    logic_bank.logic_logger.info(f'\nLogic Phase:\t\tROW LOGIC\t\t({session_info(a_session)}) (sqlalchemy before_flush)\t\t\t')

    row_sets = RowSets()  # type : RowSet

    for each_instance in a_session.dirty:
        row_sets.add_submitted(each_instance)

    for each_instance in a_session.new:
        row_sets.add_submitted(each_instance)
        row_sets.add_client_inserts(each_instance)

    """ updates first, inserts second...
        SQLAlchemy queues these on a_session.new (but *not* updates!)
        so, process the client changes, so that triggered inserts (eg. audit) aren't run twice
    """
    bug_explore = None  # None to disable, [None, None] to enable
    if bug_explore is not None:  # temp hack - order rows to explore bug (upd_order_reuse)
        temp_debug(a_session, bug_explore, row_sets)
    else:
        client_updates = list(a_session.dirty)
        for each_instance in client_updates:            # all of them, before any logic adjusts one
            ignore_client_derivations(each_instance, a_session, row_sets)
        for each_instance in client_updates:
            old_row = get_old_row(each_instance, a_session)
            logic_row = LogicRow(row=each_instance, old_row=old_row, ins_upd_dlt="upd",
                                 nest_level=0, a_session=a_session, row_sets=row_sets)
            updates += 1
            logic_row.update(reason="client")

    for each_instance in row_sets.client_inserts:  # a_session.new:
        logic_row = LogicRow(row=each_instance, old_row=None, ins_upd_dlt="ins",
                             nest_level=0, a_session=a_session, row_sets=row_sets)
        inserts += 1
        logic_row.insert(reason="client")

    # if len(a_session.deleted) > 0:
        # print("deleting")
    do_not_adjust_list = []
    for each_instance in a_session.deleted:
        if row_sets.is_delete_run(each_instance):  # by logic_row.delete(row=), or a passive_deletes cascade
            if each_instance in row_sets.deletes_run:
                do_not_adjust_list.append(row_sets.deletes_run[each_instance])
            continue
        logic_row = LogicRow(row=each_instance, old_row=None, ins_upd_dlt="dlt",
                             nest_level=0, a_session=a_session, row_sets=row_sets)
        deletes += 1
        logic_row.delete(reason="client", do_not_adjust_list = do_not_adjust_list)
        do_not_adjust_list.append(logic_row)

    # collected constraint failures (collect=True, Rule.required): one exception with all of them, before commit
    # logic and after-flush events, so nothing is published for a transaction that fails
    from logic_bank.rule_type.constraint import raise_collected_failures
    raise_collected_failures(row_sets)

    """
    Commit Logic Phase
    """
    logic_bank.logic_logger.info(f'Logic Phase:\t\tCOMMIT LOGIC\t\t({session_info(a_session)})   \t\t\t\t\t\t\t\t\t\t')
    processed_rows = dict.copy(row_sets.processed_logic_rows)  # set in LogicRow ctor
    for each_logic_row_key in processed_rows:
        each_logic_row : LogicRow = processed_rows[each_logic_row_key]
        logic_bank.engine_logger.debug("visit: " + each_logic_row.__str__())
        commit_row_events = rule_bank_withdraw.rules_of_class(each_logic_row, CommitRowEvent)
        for each_row_event in commit_row_events:
            each_logic_row.log("Commit Event")
            each_row_event.execute(each_logic_row)

    a_session.info['processed_rows'] = dict.copy(row_sets.processed_logic_rows)  # for after_flush
    a_session.info['row_sets'] = row_sets

    """
    After_flush Logic Phase
    """
def after_flush(a_session: session, a_flush_context):   #, an_instances):
    logic_bank.logic_logger.info(f'Logic Phase:\t\tAFTER_FLUSH LOGIC\t({session_info(a_session)})   \t\t\t\t\t\t\t\t\t\t')

    processed_rows = {}
    row_sets = RowSets()
    if 'processed_rows' in a_session.info:
        processed_rows = a_session.info['processed_rows']
        row_sets = a_session.info['row_sets']

    for each_logic_row_key in processed_rows:
        each_logic_row = processed_rows[each_logic_row_key] # type: LogicRow
        each_logic_row.log_engine("after_flush")
        after_flush_row_events = rule_bank_withdraw.rules_of_class(each_logic_row, AfterFlushRowEvent)
        for each_row_event in after_flush_row_events:
            each_logic_row.log("AfterFlush Event")
            each_row_event.execute(each_logic_row)
        if each_logic_row.ins_upd_dlt != "dlt":  # deleted row - nothing left to validate
            commit_constraints = rule_bank_withdraw.rules_of_class(each_logic_row, CommitConstraint)
            for each_commit_constraint in commit_constraints:
                each_logic_row.log("Commit Constraint")
                each_commit_constraint.execute(each_logic_row)
        if hasattr(each_logic_row.row, '_lb_fired_events'):
            # clear the RowEvent nesting-guard (row_event.py) - it must only suppress
            # re-fire *within* this flush cycle (e.g., an Allocate cascade loop), not
            # across separate commits on the same session-resident row instance.
            del each_logic_row.row._lb_fired_events

    use_session_lists = False
    if use_session_lists:
        # if len(a_session.deleted) > 0:
            # print("deleting")
        row_sets = RowSets()  # type : RowSet

        for each_instance in a_session.dirty:
            row_sets.add_submitted(each_instance)

        for each_instance in a_session.new:
            row_sets.add_submitted(each_instance)
            row_sets.add_client_inserts(each_instance)

        do_not_adjust_list = []
        for each_instance in a_session.deleted:
            logic_row = LogicRow(row=each_instance, old_row=None, ins_upd_dlt="dlt",
                                 nest_level=0, a_session=a_session, row_sets=row_sets)
            logic_row.delete(reason="client", do_not_adjust_list = do_not_adjust_list)
            do_not_adjust_list.append(logic_row)

        processed_rows = dict.copy(row_sets.processed_logic_rows)  # set in LogicRow ctor
        for each_instance in row_sets.client_inserts:
            each_logic_row = LogicRow(row=each_instance, old_row=None, ins_upd_dlt="ins",
                                 nest_level=0, a_session=a_session, row_sets=row_sets)
            # each_logic_row = processed_rows[each_logic_row_key]
            # logic_bank.engine_logger.log("after_flush visits: ", each_logic_row.__str__())  # FIXME
            each_logic_row.log("after_flush visits")
            commit_row_events = rule_bank_withdraw.rules_of_class(each_logic_row, AfterFlushRowEvent)
            for each_row_event in commit_row_events:
                each_logic_row.log("after_flush Commit Event (BYPASSED)")
                pass
                # each_row_event.execute(each_logic_row)
        row_sets.print_used()
    row_sets.print_used()
    logic_bank.logic_logger.info(f'\nLogic Phase:\t\tCOMPLETE\t\t\t({session_info(a_session)})       \t')

def temp_debug(a_session, bug_explore, row_cache):
    """
    do not delete - see description in examples/nw/tests/test_upd_order_reuse.py
    """
    for each_instance in a_session.dirty:
        table_name = each_instance.__tablename__
        if table_name.startswith("OrderDetail"):
            bug_explore[0] = each_instance
        else:
            bug_explore[1] = each_instance
    order_detail_first = False  # true triggers defer
    if order_detail_first:
        each_instance = bug_explore[0]
        old_row = get_old_row(each_instance, a_session)
        logic_row = LogicRow(row=each_instance, old_row=old_row, ins_upd_dlt="upd",
                             nest_level=0, a_session=a_session, row_sets=row_cache)
        logic_row.update(reason="client")
        each_instance = bug_explore[1]
        old_row = get_old_row(each_instance, a_session)
        logic_row = LogicRow(row=each_instance, old_row=old_row, ins_upd_dlt="upd",
                             nest_level=0, a_session=a_session, row_sets=row_cache)
        logic_row.update(reason="client")
    else:
        each_instance = bug_explore[1]
        old_row = get_old_row(each_instance, a_session)
        logic_row = LogicRow(row=each_instance, old_row=old_row, ins_upd_dlt="upd",
                             nest_level=0, a_session=a_session, row_sets=row_cache)
        logic_row.update(reason="client")
        each_instance = bug_explore[0]
        old_row = get_old_row(each_instance, a_session)
        logic_row = LogicRow(row=each_instance, old_row=old_row, ins_upd_dlt="upd",
                             nest_level=0, a_session=a_session, row_sets=row_cache)
        logic_row.update(reason="client")
