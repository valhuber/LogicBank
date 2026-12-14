from __future__ import annotations
import re
import sqlalchemy
from sqlalchemy.orm import object_mapper

from logic_bank import engine_logger
# from logic_bank.exec_row_logic.logic_row import LogicRow
from logic_bank.rule_bank import rule_bank_withdraw
# from sqlalchemy.orm import mapperlib

# Circular imports prevent these (geesh ** 2):
# https://stackoverflow.com/questions/33837918/type-hints-solve-circular-dependency
from logic_bank.rule_bank.rule_bank import RuleBank, TableRules  # circular import
# from logic_bank.logic import Base  # circular import
# from logic_bank.rule_bank import rule_bank_setup
# from logic_bank.rule_type import log_dependency
from logic_bank.util import prt


def takes_logic_row(condition) -> bool:
    """True if a condition lambda takes (row, logic_row), not just (row): LogicBank 1.34.13.
    logic_row gives the lambda old_row, is_inserted() / is_updated() / is_deleted(), are_attributes_changed() ..."""
    if condition is None or not callable(condition):
        return False
    cached = getattr(condition, "_lb_takes_logic_row", None)
    if cached is not None:
        return cached
    import inspect
    try:
        params = [each for each in inspect.signature(condition).parameters.values()
                  if each.kind in (each.POSITIONAL_ONLY, each.POSITIONAL_OR_KEYWORD) and each.default is each.empty]
        result = len(params) >= 2
    except (TypeError, ValueError):
        result = False
    try:
        condition._lb_takes_logic_row = result
    except (AttributeError, TypeError):
        pass
    return result


def eval_condition(condition, logic_row) -> bool:
    """Evaluate an as_condition / if_condition lambda: condition(row), or condition(row, logic_row) (1.34.13)."""
    if takes_logic_row(condition):
        return condition(logic_row.row, logic_row)
    return condition(logic_row.row)


def is_edge(when_condition, logic_row) -> bool:
    """when_condition: the one-argument form, when_condition(row), fires on the change that makes it True (it was False,
    or the row is new): LogicBank evaluates it on old_row and on row. The two-argument form (1.34.13),
    when_condition(row, logic_row), states the edge itself (eg, logic_row.old_row.status == 'review' and
    row.status == 'submitted'), so it is evaluated once and fires when True."""
    if when_condition is None:
        return True
    if takes_logic_row(when_condition):
        return when_condition(logic_row.row, logic_row) == True
    now = when_condition(logic_row.row) == True
    before = False
    if logic_row.is_updated() and logic_row.old_row is not None:
        before = when_condition(logic_row.old_row) == True
    return now and not before


class AbstractRule(object):

    def __init__(self, decl_meta: sqlalchemy.orm.DeclarativeMeta):
        #  failed -- mapped_class = get_class_by_table(declarative_base(), a_table_name)  # User class
        if isinstance(decl_meta, sqlalchemy.orm.DeclarativeMeta):
            self._decl_meta = decl_meta
            """ SQLAlchemy class definition """
            class_name = self.get_class_name(decl_meta)
            self.table = class_name
            self._load_error = None # rule-load failures (detected during activation)
            """ load error detected during activation (None means ok so far) """
        elif isinstance(decl_meta, str):
            rule_bank = RuleBank()
            mapper = rule_bank.get_mapper_for_class_name(decl_meta)
            if mapper is not None:
                self._decl_meta = mapper.class_
                self.table = decl_meta
            else:
                self._load_error = "rule definition error, not mapped class name: " + str(decl_meta) 
                self.table = f"unknown name: {decl_meta}"           
        else:
            self._load_error = "rule definition error, not mapped class or class_name: " + str(decl_meta)
            self.table = f"unknown object: {decl_meta}" 
        self._dependencies = []
        """
        list of attributes this rule refers to, including parent.attribute
        """
        self.name = None
        """ rule name, unqualified (eg, credit_limit_check); see get_name() """
        self._explicit_name = False
        """ True if the name was declared (name=), False if defaulted - only declared names must be unique """

    def get_name(self) -> str:
        """
        Qualified rule name, <Table>.<name> (eg, Customer.credit_limit_check), or None if the rule has no name.

        Derivations are named by the column they derive (Order.amount_total).  Constraints and events take
        name= when declared, else default to their calling function's name (none for lambdas).
        Requirements refer to rules by this name.
        """
        if self.name is None:
            return None
        return f"{self.table}.{self.name}"

    def _set_name(self, name: str, calling: object = None):
        """ name= if declared, else the calling function's name (None for lambdas / no function) """
        if name is not None:
            self.name = name
            self._explicit_name = True
        elif calling is not None and getattr(calling, "__name__", "<lambda>") != "<lambda>":
            self.name = calling.__name__

    def get_referenced_attributes(self) -> list[str]:
        referenced_attributes = []
        return referenced_attributes


    def execute(self, logic_row: object):
        logic_row.row_sets.rules_fired.add(self)

    def get_class_name(self, decl_meta: sqlalchemy.orm.DeclarativeMeta) -> str:
        """
        extract class name from class_
        eg, OrderDetail from <class 'nw.logic.models.OrderDetail'>
        """
        nodal_name = str(decl_meta)
        nodes = nodal_name.split('.')
        class_name = nodes[len(nodes) - 1]
        class_name = class_name[0: len(class_name) - 2]
        return class_name  # FIXME design - got to be a better way

    def parse_dependencies(self, rule_text: str):
        """
        Split rule_text into space-separated words
        Set <rule>._dependencies() to all words starting with "row."

        Fix: strip ALL leading '(' and trailing ')', '),', ',' from the_word
        using the_word consistently (not each_word) to handle multiple parens
        like ((row.foo)) or (row.foo),

        A 3+-node token (row.X.Y...) is only a genuine parent reference if X is
        an actual relationship on the mapped class - see _is_relationship_node().
        Without this check, any chained attribute access on a plain column
        (row.code.zfill(8), or a sub-query fragment like
        row.id_customer).scalar()) is wrongly registered as a dependency: it
        either passes validation and later crashes _get_parent_role_def
        ("FIXME invalid role name") on every update, or fails validation and
        kills LogicBank.activate() outright for the WHOLE rule set - see
        https://github.com/valhuber/LogicBank/issues/21 and
        system/LogicBank-Internal-Dev/spurious-parent-dependency.md.
        """
        words = rule_text.split()
        # if 'row.CreditLimit)' in rule_text:
        #     pass  # good breakpoint
        for each_word in words:
            for part in each_word.replace('{', '(').split('('):  # max(row.Balance,  and f-strings: f"at {row.x}"
                the_word = part.lstrip("(").rstrip("),}\"'")
                if the_word.startswith("row."):  # allow Cust.CreditLimit?
                    the_word = re.match(r'row(\.[A-Za-z_]\w*)+', the_word).group(0)  # f"{row.name}:" -> row.name
                    dependencies = the_word.split('.')
                    if len(dependencies) == 2:
                        self._dependencies.append(dependencies[1])
                    elif self._is_relationship_node(dependencies[1]):
                        self._dependencies.append(dependencies[1] +
                                                  "." + dependencies[2])
                        self.update_referenced_parent_attributes(dependencies)
                    elif self._is_column_node(dependencies[1]):
                        # method call on an own column (eg row.code.zfill(8)) - depends on code
                        self._dependencies.append(dependencies[1])
                    # else: not a column nor a relationship (eg a sub-query fragment
                    # like row.id_customer).scalar()) - drop it

    def _is_relationship_node(self, node_name: str) -> bool:
        """
        True iff node_name is an actual SQLAlchemy relationship on this rule's
        mapped class (self._decl_meta) - ie, row.<node_name>.<attr> is really a
        parent/child reference, not a chained method/attribute call on a plain
        column (row.code.zfill) or a parenthesis-stripping artifact
        (row.id_customer).scalar - see parse_dependencies() and issue #21).
        """
        decl_meta = getattr(self, '_decl_meta', None)
        if decl_meta is None:
            return False
        try:
            mapper = sqlalchemy.orm.class_mapper(decl_meta)
        except sqlalchemy.exc.SQLAlchemyError:
            return False
        return node_name in mapper.relationships

    def _is_column_node(self, node_name: str) -> bool:
        """
        True iff node_name is a mapped column of this rule's class - ie, row.<node_name>.<method>
        is a method call on an own column (row.code.zfill(8)), which depends on that column.
        """
        decl_meta = getattr(self, '_decl_meta', None)
        if decl_meta is None:
            return False
        try:
            mapper = sqlalchemy.orm.class_mapper(decl_meta)
        except sqlalchemy.exc.SQLAlchemyError:
            return False
        return node_name in mapper.column_attrs

    def update_referenced_parent_attributes(self, dependencies: list):
        """
        Used by Formulas and constraints log their dependence on parent attributes
        This sets RuleBank.TableRules[mapped_class].referring_children
        dependencies is a list

        But, can't do this now, because meta_contains_role_name = False
        So, do it on the fly in logic_row (which is an ugh)
        """
        meta_contains_role_name = False
        if meta_contains_role_name is False:
            return
        else:
            meta_data = rule_bank_withdraw.get_meta_data()
            child_meta = meta_data.tables[self.table]
            parent_role_name = dependencies[1]
            foreign_keys = child_meta.foreign_keys
            for each_foreign_key in foreign_keys:  # eg, OrderDetail has OrderHeader, Product
                each_parent_class_name = each_foreign_key.name
                each_parent_role_name = each_foreign_key.key
                if parent_role_name == each_parent_role_name:  # eg, OrderHeader
                    rule_bank = RuleBank()
                    if each_parent_class_name not in rule_bank.orm_objects:
                        self._tables[rule_bank] = TableRules()
                    table_rules = self._tables[rule_bank]
                    if table_rules.referring_children is None:
                        table_rules.referring_children = {}
                    if parent_role_name not in table_rules.referring_children:
                        table_rules.referring_children[parent_role_name] = []
                    table_rules.referring_children.append(dependencies[2])
                    engine_logger.debug(prt("child parent dependency: " + dependencies[1]))
                    break
