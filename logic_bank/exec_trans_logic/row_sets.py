from __future__ import annotations
from typing import List, TypeVar, Dict

from sqlalchemy import inspect
from sqlalchemy.engine import base

from logic_bank import logic_bank
from logic_bank.exec_row_logic.logic_row import LogicRow
import logic_bank


class RowSets():
    """
    Sets of rows used in transaction
        * processed_rows: Dict of all the logic_rows processed in this transaction, by row instance (no dups)
            Used to drive commit events/constraints
        * submitted_rows: set of rows submitted by client
            Used to avoid adjusting altered rows

    Presumes that sqlalchemy returns same instance for multiple queries.
    """

    def __init__(self):
        self.processed_logic_rows = {}  # type: Dict[base, 'LogicRow']
        self.processed_rows = set()     # type: Dict[base, 'LogicRow']
        self.submitted_row = set()
        self.rules_fired = set()
        self.client_inserts = {}  # dict, not set: keeps insertion order (issue #35) - set() iterates in hash order
        self.locked_parents = set()  # identity keys of parents already read with a lock in this flush (issue #36)
        self.deletes_run = {}  # row -> LogicRow whose delete logic ran, so it runs once per row (1.36.04)
        self.constraint_failures = []  # collected constraint failures (collect=True, Rule.required): raised after row logic

    def add_processed_logic(self, logic_row: 'LogicRow'):
        """
        Denote row processed, for later commit events/constraints
        See LogicRow.__init__
        """
        self.processed_rows.add(logic_row.row)
        if logic_row.row not in self.processed_logic_rows:
            self.processed_logic_rows[logic_row.row] = logic_row

    def add_delete_run(self, logic_row: 'LogicRow'):
        """ a row can be deleted by the client, an event, SQLAlchemy's cascade and LogicBank's (passive_deletes) """
        self.deletes_run[logic_row.row] = logic_row

    def is_delete_run(self, row: base) -> bool:
        """ in this flush, or in an earlier one of this transaction (SQLAlchemy 2.1 autoflushes in session.delete, and
        then queues the deleted children still in a loaded collection again) """
        return row in self.deletes_run or inspect(row).was_deleted

    def add_submitted(self, row: base):
        self.submitted_row.add(row)

    def is_submitted(self, row: base) -> bool:
        result = row in self.submitted_row
        return result

    def remove_submitted(self, logic_row: LogicRow):
        if logic_row.row in self.submitted_row:
            self.submitted_row.remove(logic_row.row)

    def add_client_inserts(self, row: base):
        self.client_inserts[row] = None

    def is_client_insert(self, row: base) -> bool:
        result = row in self.client_inserts
        return result

    def print_used(self):
        """ logs all rules *used8 in the transaction (from self.rules_fired)
        """
        def obj_name(obj):
            return obj.table

        sorted_used = sorted((r for r in self.rules_fired if not getattr(r, '_lb_internal', False)), key=obj_name)
        logic_bank.logic_logger.info(f'\nThese Rules Fired (see Logic Phases, above, for actual order):\t\t##')
        rule_num = 1
        last_table = ""
        for each_rule in sorted_used:
            if each_rule.table != last_table:
                last_table = each_rule.table
                logic_bank.logic_logger.info(f'  {each_rule.table}\t\t##')
            logic_bank.logic_logger.info(f'    {rule_num}. {str(each_rule)}\t\t##')
            rule_num += 1
        # logic_bank.logic_logger.info(f'\nEnd Rules Fired')


