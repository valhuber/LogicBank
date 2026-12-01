import inspect
from decimal import Decimal
from typing import Callable
import sqlalchemy
from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.rule_type.row_event import EarlyRowEvent

# see logicbank - examples/payment_allocation
# not currently tested in ApiLogicServer...

class Allocate(EarlyRowEvent):
    """
    Allocates anAmount from a Provider to Recipients, creating Allocation rows.

    The allocation row is linked to the provider and, when it has a relationship to the recipient's class, to the
    recipient.  When it has none (1.34.10) - eg a payment line, whose detail row under it points to the installment -
    the allocator links it: an allocator with 3 parameters receives the recipient
    (allocation_logic_row, provider_logic_row, recipient).  An allocator may decline a recipient by not inserting the
    allocation row: the row is discarded (1.34.10).

    @see https://github.com/valhuber/LogicBank/wiki/Sample-Project---Allocation
    """
    def __init__(self, provider: object,
                 creating_allocation: object,  # eg, PaymentAllocation (junction)
                 recipients: Callable = None,
                 while_calling_allocator: Callable = None,
                 allow_event_nesting: bool = False,
                 name: str = None):
        self.recipients = recipients
        if recipients is None:
            raise Exception("Recipients lambda is required")
        self.creating_allocation = creating_allocation  # Custom Rule Arguments
        self.while_calling_allocator = while_calling_allocator
        self._allocator_takes_recipient = False
        if while_calling_allocator is not None:
            try:
                self._allocator_takes_recipient = len(inspect.signature(while_calling_allocator).parameters) >= 3
            except (TypeError, ValueError):
                pass
        self._links_to_recipient = {}  # recipient class -> allocation class has a relationship to it
        super(Allocate, self).__init__(provider, None, allow_event_nesting=allow_event_nesting, name=name)

    def _allocation_has_parent(self, recipient) -> bool:
        """True if the allocation class has a many-to-one relationship to the recipient's class (cached)."""
        recipient_class = type(recipient)
        if recipient_class not in self._links_to_recipient:
            relationships = sqlalchemy.inspect(self.creating_allocation).relationships
            self._links_to_recipient[recipient_class] = any(
                each.direction == sqlalchemy.orm.interfaces.MANYTOONE and each.mapper.class_ is recipient_class
                for each in relationships)
        return self._links_to_recipient[recipient_class]

    def __str__(self):
        creating = str(self.creating_allocation)
        nodes = creating.split('.')
        last_node = nodes[len(nodes)-1]
        last_node = last_node[0: len(last_node)-2]
        return f'Allocate Rule, creating: {last_node}'

    def execute(self, logic_row: LogicRow):
        """
        Called by logic engine, overriding generic EarlyEvent rule.

        Creates allocation row for each recipient until while_calling_allocator returns false

        :return:
        """
        if logic_row.is_deleted():
            return self  # nothing to allocate for a provider being deleted (early events also run on delete; 1.34.10)
        if not self._check_and_mark_fired(logic_row):
            return self  # allow_event_nesting=False (default): suppress nested re-fire
        logic_row.log(f'BEGIN {str(self)}')
        provider = logic_row
        to_recipients = self.recipients(provider)
        for each_recipient in to_recipients:
            old_way = False
            if old_way:
                new_allocation = self.creating_allocation()
                new_allocation_logic_row = LogicRow(row=new_allocation, old_row=new_allocation,
                                                    ins_upd_dlt="ins",
                                                    nest_level=provider.nest_level + 1,
                                                    a_session=provider.session,
                                                    row_sets=provider.row_sets)
            else:
                new_allocation_logic_row = logic_row.new_logic_row(self.creating_allocation)
            new_allocation_logic_row.link(to_parent=provider)
            if self._allocation_has_parent(each_recipient):  # else the allocator links it (1.34.10)
                each_recipient_logic_row = LogicRow(row=each_recipient, old_row=each_recipient,
                                                    ins_upd_dlt="*", nest_level=0,
                                                    a_session=provider.session,
                                                    row_sets=None)
                new_allocation_logic_row.link(to_parent=each_recipient_logic_row)
            if self.while_calling_allocator is not None:
                if self._allocator_takes_recipient:
                    allocator = self.while_calling_allocator(new_allocation_logic_row, provider, each_recipient)
                else:
                    allocator = self.while_calling_allocator(new_allocation_logic_row,
                                                             provider)
            else:
                allocator = self.while_calling_allocator_default(new_allocation_logic_row,
                                                                 provider)
            if new_allocation_logic_row.reason == "?":   # the allocator declined it: never inserted (1.34.10)
                self._discard(new_allocation_logic_row, provider)
            if not allocator:
                break
        provider.log(f'END {str(self)}')  # last log for payment_allo example
        return self

    def _discard(self, allocation_logic_row, provider_logic_row):
        """Removes an allocation row the allocator did not insert: linking it to the provider put it in the
        provider's collection (and so the session), and it would otherwise be saved empty at flush."""
        allocation = allocation_logic_row.row
        for each_relationship in sqlalchemy.inspect(type(provider_logic_row.row)).relationships:
            if each_relationship.direction == sqlalchemy.orm.interfaces.ONETOMANY:
                children = getattr(provider_logic_row.row, each_relationship.key, None)
                if children is not None and allocation in children:
                    children.remove(allocation)
        session = provider_logic_row.session
        if allocation in session:
            session.expunge(allocation)

    def while_calling_allocator_default(self, allocation_logic_row, provider_logic_row) -> bool:
        """
        Called for each created allocation, to
            * insert the created allocation (triggering rules that compute `Allocation.AmountAllocated`)
            * reduce Provider.AmountUnAllocated
            * return boolean indicating whether Provider.AmountUnAllocated > 0 (remains)

        This uses default names:
            * provider.Amount
            * provider.AmountUnallocated
            * allocation.AmountAllocated

        To use your names, copy this code and alter as as required

        :param allocation_logic_row: allocation row being created
        :param provider_logic_row: provider
        :return: provider has AmountUnAllocated remaining
        """

        if provider_logic_row.row.AmountUnAllocated is None:
            provider_logic_row.row.AmountUnAllocated = provider_logic_row.row.Amount  # initialization

        allocation_logic_row.insert(reason="Allocate " + provider_logic_row.name)  # triggers rules, eg AmountAllocated

        provider_logic_row.row.AmountUnAllocated = \
            provider_logic_row.row.AmountUnAllocated - allocation_logic_row.row.AmountAllocated

        return provider_logic_row.row.AmountUnAllocated > 0  # terminate allocation loop if none left
