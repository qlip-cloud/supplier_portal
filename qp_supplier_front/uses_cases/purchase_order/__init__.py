MASTER_SETUP_DOCTYPE = "qp_SP_MasterSetup"


def pad_order_confirmation_no(value, enabled, length, fill_char):
    """Left-pad the purchase order number when the autofill is enabled.

    Fail-safe: disabled autofill, empty values, invalid length/fill char, or
    values that already reach the target length are returned unchanged.
    """
    if not enabled or value is None:
        return value

    text = str(value)
    target_length = _to_target_length(length)
    fill = "" if fill_char is None else str(fill_char)
    if (not text or target_length <= 0 or len(text) >= target_length
            or len(fill) != 1):
        return text

    return (fill * (target_length - len(text))) + text


def _to_target_length(length):
    try:
        return int(length)
    except (TypeError, ValueError):
        return 0


def _get_padding_config():
    """Read the autofill config from MasterSetup (disabled on any failure)."""
    try:
        import frappe

        return {
            "enabled": bool(
                frappe.db.get_single_value(
                    MASTER_SETUP_DOCTYPE, "purchase_order_autofill"
                )
            ),
            "length": frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, "purchase_order_name_length"
            ),
            "fill_char": frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, "purchase_order_fill_char"
            ),
        }
    except Exception:
        return {"enabled": False, "length": None, "fill_char": None}


def set_name(doc, method):
    if not doc.is_new():
        return

    if doc.order_confirmation_no:
        config = _get_padding_config()
        order_confirmation_no = pad_order_confirmation_no(
            doc.order_confirmation_no,
            config.get("enabled"),
            config.get("length"),
            config.get("fill_char"),
        )
        doc.order_confirmation_no = order_confirmation_no
        doc.name = order_confirmation_no
        doc.qp_order_confirmation_no = order_confirmation_no
        doc.qp_order_id = order_confirmation_no
        doc.qp_create_date = doc.transaction_date
        doc.flags.name_set = True

    _set_item_rate(doc)


def _set_item_rate(doc):
    for item in doc.get("items") or []:
        if not item.rate and item.qp_unit_cost:
            item.rate = item.qp_unit_cost
