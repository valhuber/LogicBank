from typing import Callable
from logic_bank.extensions.allocate import Allocate
from logic_bank.extensions.copy_row import CopyRow
from logic_bank.extensions.copy_children import CopyChildren
from logic_bank.extensions.keep_old_if_empty import KeepOldIfEmpty

"""
Logic Bank supports Rule Extensions, of Event Rules.
Rule Extensions are called when event rules are called,
and support Custom Rule Arguments (@see allocate).

Extend this class with your own Rule Extensions.

This class 'publishes' rules built by providers, for consumers.

It enables
    1. Discovery of rules
    2. Code completion for Custom Rule Arguments
"""


class RuleExtension:
    """Invoke these functions to *define* rules.

    Rules are *not* run as they are defined,
    they are run when you issue session.commit()

    Use code completion to discover rules

    .. _Rule Extensibility:
   https://github.com/valhuber/LogicBank/wiki/Rule-Extensibility

    """

    @staticmethod
    def allocate(provider: object = None,
                 recipients: Callable = None,
                 while_calling_allocator: Callable = None,
                 creating_allocation: object = None):
        """
        Allocates anAmount from a Provider to Recipients, creating Allocation rows

        In your rule_bank:

            RuleExtension.allocate(provider=Payment,
                                   recipients=unpaid_orders,
                                   creating_allocation=PaymentAllocation,
                                   while_calling_allocator: my_allocator)

        @see https://github.com/valhuber/LogicBank/wiki/Sample-Project---Allocation
        """
        return Allocate(provider=provider,
                        recipients=recipients,
                        creating_allocation=creating_allocation,
                        while_calling_allocator=while_calling_allocator)

    @staticmethod
    def copy_row(copy_from: object = None,
             copy_to: object = None,
             copy_when: Callable = None,
             initialize_target: Callable = None):
        """
        Copies like-named attrs from copy_from (current row) to copy_to, e.g.,

            RuleExtension.copy(copy_from=Employee,
                copy_to=EmployeeAudit,
                copy_when=lambda logic_row: logic_row.are_attributes_changed([Employee.Salary, Employee.Title]))

        initialize_target(target_logic_row, source_logic_row), optional: called after the like-named copy, before
        the insert, for columns the copy cannot fill, such as old values (source_logic_row.old_row is the row before
        this change):

            initialize_target=lambda target, source: setattr(target.row, "OldSalary", source.old_row.Salary)

        The audit row is inserted with insert(), so its own rules (Rule.copy, formulas) run on it.
        """
        return CopyRow(copy_from = copy_from,
                       copy_to = copy_to,
                       copy_when = copy_when,
                       initialize_target = initialize_target)

    @staticmethod
    def keep_old_if_empty(on: object = None,
                          columns: list = None,
                          zero_is_empty: list = None,
                          name: str = None):
        """
        On update, an empty incoming value keeps the stored one: a legacy form that saves every field, blanks
        included, must not wipe values (the screen that sent it may not show them).

            RuleExtension.keep_old_if_empty(on=Shipment,
                                            columns=[Shipment.entry_location, Shipment.remarks],
                                            zero_is_empty=[Shipment.declared_value])

        Empty: None or a blank string; for zero_is_empty columns, also 0.  Updates only.  Runs as an early row
        event, so the other rules see the restored values.  Note: users cannot clear these fields.
        """
        return KeepOldIfEmpty(on=on, columns=columns, zero_is_empty=zero_is_empty, name=name)

''' considering this, but the copy_from would need to be a lambda...?
    @staticmethod
    def copy_children(copy_from: object = None,
                      copy_to: object = None,
                      copy_when: Callable = None):
        """
        Event handler to copy multiple children types to self from copy_from children.

        Eg. RowEvent on Order
            which = dict(OrderDetailList = None)
            logic_row.copy_children(copy_from=row.parent, which_children=which)
        """
        return CopyChildren(copy_from = copy_from,
                            copy_to = copy_to,
                            copy_when = copy_when)  # constructs rule object
'''