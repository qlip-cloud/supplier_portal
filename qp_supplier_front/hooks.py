from . import __version__ as app_version

app_name = "qp_supplier_front"
app_title = "Qp Supplier Front"
app_publisher = "Rafael Licett"
app_description = "Front Supplier"
app_icon = "octicon octicon-file-directory"
app_color = "grey"
app_email = "Rafael.licettt@mentum.group"
app_license = "MIT"

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/qp_supplier_front/css/qp_supplier_front.css"
# app_include_js = "/assets/qp_supplier_front/js/qp_supplier_front.js"

# include js, css files in header of web template

web_include_css = "/assets/qp_supplier_front/css/qp_supplier_front.css"
web_include_js = ["/assets/qp_supplier_front/js/qp_supplier_front.js", "/assets/qp_supplier_front/js/api_connection.js"]

update_website_context = [
    "qp_supplier_front.services.role_resolver.update_website_context"
]

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "qp_supplier_front/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
doctype_js = {
    "Supplier": "public/js/supplier.js"
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
#	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Installation
# ------------

# before_install = "qp_supplier_front.install.before_install"
# after_install = "qp_supplier_front.install.after_install"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "qp_supplier_front.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Registrar a archivo (services/inbound_api_log.py) los requests de API que
# fallan al insertar Purchase Order / Purchase Receipt. El doc_event
# after_insert solo cubre los inserts exitosos; estos controllers capturan la
# excepcion de _validate_links y demas errores del insert.
override_doctype_class = {
    "Purchase Order": "qp_supplier_front.overrides.purchase_order.QpPurchaseOrder",
    "Purchase Receipt": "qp_supplier_front.overrides.purchase_receipt.QpPurchaseReceipt"
}

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
    "Sales Order": {
        "before_insert": "qp_supplier_front.uses_cases.sales_order.set_name"
    },
    "Purchase Order": {
        "before_insert": "qp_supplier_front.uses_cases.purchase_order.set_name",
        "after_insert": [
            "qp_supplier_front.services.inbound_api_log.log_inbound_api_request",
            "qp_supplier_front.resources.documenteme.so_revalidation.after_purchase_order_insert"
        ]
    },
    "Purchase Receipt": {
        "before_insert": "qp_supplier_front.uses_cases.receipts.set_name",
        "after_insert": [
            "qp_supplier_front.resources.documenteme.receipt_trigger.on_receipt_created",
            "qp_supplier_front.services.inbound_api_log.log_inbound_api_request"
        ]
    },
    "qp_SP_PurchaseInvoiceBC": {
        "on_update": "qp_supplier_front.resources.documenteme.confirmation.on_purchase_invoice_bc_update"
    },
    "qp_SP_CollectionAccounts": {
        "after_insert": "qp_supplier_front.resources.collection_accounts.collection_accounts.on_collection_account_insert"
    },
    "qp_SP_DocumentDetail": {
        "validate": "qp_supplier_front.resources.documenteme.immutability.validate",
        "before_save": "qp_supplier_front.resources.documenteme.timeline.on_document_before_save"
    }
}

on_login = [
    "qp_supplier_front.redirect.login.normalize_login_user"
]

on_session_creation = [
    "qp_supplier_front.redirect.login.on_session_creation_redirect"
]

get_website_user_home_page = "qp_supplier_front.redirect.login.get_home_page"

# Scheduled Tasks
# ---------------

scheduler_events = {
 	"cron": {
		"* * * * *": [
			"qp_supplier_front.resources.documenteme.event_dispatch.dispatch_pending_events"
		],
		"0 6 * * *": [
			"qp_supplier_front.uses_cases.documents.sync_all_whitelist.sync_all"
		],
		"0 12 * * *": [
			"qp_supplier_front.taks.sync.all"
		],
		"0 1 * * *": [
			"qp_supplier_front.uses_cases.purchase_invoice.sync_by_supplier.sync_incremental"
		],
		"0 0 * * *": [
			"qp_supplier_front.uses_cases.payment_receipt.sync_by_supplier.sync_incremental"
		],
		"0 2 * * 6": [
			"qp_supplier_front.uses_cases.payment_receipt.sync_by_supplier.sync_full_job"
		],
		"0 3 * * 6": [
			"qp_supplier_front.uses_cases.purchase_invoice.sync_by_supplier.sync_full_job"
		],
    },
 	"daily": [
    	"qp_supplier_front.uses_cases.information.tasks.daily"
 		#"qp_supplier_front.tasks.daily"
 	]
# 	"hourly": [
# 		"qp_supplier_front.tasks.hourly"
# 	],
# 	"weekly": [
# 		"qp_supplier_front.tasks.weekly"
# 	]
# 	"monthly": [
# 		"qp_supplier_front.tasks.monthly"
# 	]
}

# Testing
# -------

# before_tests = "qp_supplier_front.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "qp_supplier_front.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "qp_supplier_front.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]


# User Data Protection
# --------------------

#user_data_fields = [
#	{
#		"doctype": "{doctype_1}",
#		"filter_by": "{filter_by}",
#		"redact_fields": ["{field_1}", "{field_2}"],
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_2}",
#		"filter_by": "{filter_by}",
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_3}",
#		"strict": False,
#	},
#	{
#		"doctype": "{doctype_4}"
#	}
#]

# Authentication and authorization
# --------------------------------

auth_hooks = [
	"qp_supplier_front.services.inbound_api_log.log_inbound_api_request_received"
]

# Fixtures
fixtures = [
    {
        "dt": "Custom Field",
        "filters": [["name", "in", [
            "Bank-qp_aba_number",
            "Bank-qp_swift_number",
            "Bank Account-qp_iban_number",
            "Bank Account-qp_routing_code",
            "Contact-qp_contact_type"
        ]]]
    },
    {"doctype": "Custom DocPerm", "filters": [
        ["role", "=", "Customer"]
    ]},
    {"dt": "qp_SP_OCType"},
]

before_request = [
    "qp_supplier_front.util.uppercase_utils.uppercase_form_inputs"
]


