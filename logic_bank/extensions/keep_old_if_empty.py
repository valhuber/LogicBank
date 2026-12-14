from typing import List
from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.rule_type.row_event import EarlyRowEvent


class KeepOldIfEmpty(EarlyRowEvent):
    """
    On update, an empty incoming value (None, blank, or 0 for zero_is_empty) keeps the stored one.
    An early row event, so formulas, sums and constraints see the restored values.  See LogicRow.keep_old_if_empty.
    """
    def __init__(self, on: object, columns: List, zero_is_empty: List = None, name: str = None):
        self.columns = list(columns or [])
        self.zero_is_empty = list(zero_is_empty or [])

        def keep_old_if_empty(row, old_row, logic_row: LogicRow):
            logic_row.keep_old_if_empty(self.columns, zero_is_empty=self.zero_is_empty)

        super(KeepOldIfEmpty, self).__init__(on_class=on, calling=keep_old_if_empty, name=name)

