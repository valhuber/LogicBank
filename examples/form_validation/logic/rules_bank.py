from logic_bank.logic_bank import Rule
from logic_bank.extensions.rule_extensions import RuleExtension
from examples.form_validation.db.models import Shipment, Party

published = []   # after-flush events: must not run for a transaction whose collected constraints fail


def declare_logic():
    RuleExtension.keep_old_if_empty(on=Shipment,
                                    columns=[Shipment.entry_location, Shipment.remarks],
                                    zero_is_empty=[Shipment.declared_value])
    Rule.formula(derive=Shipment.location_label, as_expression=lambda row: f"Entry at {row.entry_location}")  # an f-string: its fields are dependencies (1.36.00)

    on_submit = lambda row: row.status == 'SU'
    Rule.required(on=Shipment, columns=[Shipment.entry_location, Shipment.declared_value],
                  zero_is_empty=[Shipment.declared_value], when=on_submit)

    Rule.required(on=Party, columns=[Party.name, Party.city, Party.country])
    Rule.required(on=Party, columns=[Party.state, Party.postal_code], when=lambda row: row.country in ('US', 'CA'))
    Rule.required(on=Party, any_of=[Party.fax, Party.email], when=lambda row: row.role == 'I')
    Rule.constraint(validate=Party, as_condition=lambda row: row.email is None or '@' in row.email,
                    error_msg="Party {row.name}: email {row.email} is not valid", collect=True)

    def publish(row, old_row, logic_row):
        published.append(row.id)
    Rule.after_flush_row_event(on_class=Shipment, calling=publish)
