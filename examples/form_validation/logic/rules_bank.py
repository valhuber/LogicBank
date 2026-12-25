from logic_bank.logic_bank import Rule
from logic_bank.extensions.rule_extensions import RuleExtension
from examples.form_validation.db.models import Shipment, Party, ShipmentAudit

published = []   # after-flush events: must not run for a transaction whose collected constraints fail


def declare_logic():
    RuleExtension.keep_old_if_empty(on=Shipment,
                                    columns=[Shipment.entry_location, Shipment.remarks],
                                    zero_is_empty=[Shipment.declared_value])
    Rule.formula(derive=Shipment.location_label, as_expression=lambda row: f"Entry at {row.entry_location}")  # an f-string: its fields are dependencies (1.36.00)

    on_submit = lambda row: row.status == 'SU'
    Rule.required(on=Shipment, columns=[Shipment.entry_location, Shipment.declared_value],
                  zero_is_empty=[Shipment.declared_value], when=on_submit)

    Rule.count(derive=Shipment.party_count, as_count_of=Party)          # its adjustments re-check the Shipment
    Rule.constraint(validate=Shipment, as_condition=lambda row: row.remarks != 'bad',
                    error_msg="Remarks are not valid, with {row.party_count} parties", collect=True)

    Rule.constraint(validate=Shipment, as_condition=lambda row: row.remarks != 'needs party' or row.party_count > 0, error_msg="A party is required", collect=True)
    Rule.required(on=Party, columns=[Party.name, Party.city, Party.country])
    Rule.required(on=Party, columns=[Party.state, Party.postal_code], when=lambda row: row.country in ('US', 'CA'))
    Rule.required(on=Party, any_of=[Party.fax, Party.email], when=lambda row: row.role == 'I')
    Rule.constraint(validate=Party, as_condition=lambda row: row.email is None or '@' in row.email,
                    error_msg="Party {row.name}: email {row.email} is not valid", collect=True)

    RuleExtension.copy_row(copy_from=Shipment, copy_to=ShipmentAudit,                 # audit status changes (1.36.01)
                           copy_when=lambda logic_row: logic_row.is_updated() and logic_row.are_attributes_changed([Shipment.status]),
                           initialize_target=lambda target, source: setattr(target.row, "old_status", source.old_row.status))

    def publish(row, old_row, logic_row):
        published.append(row.id)
    Rule.after_flush_row_event(on_class=Shipment, calling=publish)
