$(document).ready(function () {

    function documentemeBackend() {
        var backend = String($("#area").attr("data-documenteme-backend") || "BC").toUpperCase();
        return backend === "GP" ? "GP" : "BC";
    }

    function createdInBackendMessage(action) {
        return "Las facturas creadas en " + documentemeBackend() +
            " no se pueden " + action + ". Desmar\u00e1quelas para continuar.";
    }

    // Paginacion propia contra render_more (el paginador global de
    // qp_supplier_front.js pertenece a documenteme). Se conserva el filtro
    // propio .ci-filter para no disparar filter_init() global.
    var currentPage = 0;
    var loading = false;
    var no_more = false;
    var filterPending = false;
    var requestSeq = 0;
    var debounceTimer = null;
    var assignTargetDoc = null;
    var today = new Date().toISOString().split("T")[0];

    $(window).off("scroll");

    function escapeHtml(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function fmtFilters() {
        var f = {};

        // Se envia para mantener el contrato actual; el backend tambien lo
        // fuerza en servidor.
        f["qp_sync_flow"] = "COLLECTION";

        var nit = $("#nvpro_ndoc").val();
        if (nit && String(nit).trim()) {
            f["nvpro_ndoc"] = ["like", String(nit).trim() + "%"];
        }

        var supplierName = $("#nvpro_nomb").val();
        if (supplierName && String(supplierName).trim()) {
            f["nvpro_nomb"] = ["like", "%" + String(supplierName).trim() + "%"];
        }

        var invoice = $("#nvfac_nume").val();
        if (invoice && String(invoice).trim()) {
            f["nvfac_nume"] = ["like", String(invoice).trim() + "%"];
        }

        var docType = $("#nvtip_docu").val();
        if (docType && docType !== "0") {
            f["nvtip_docu"] = ["like", String(docType).trim() + "%"];
        }

        var status = $("#qp_status").val();
        if (status && status !== "0") {
            f["qp_status"] = ["like", String(status).trim() + "%"];
        }

        var dateKey = $("#start_date").data("date_key") || "nvfac_fech";
        var start = $("#start_date").val() ? String($("#start_date").val()).trim() : "";
        var end = $("#end_date").val() ? String($("#end_date").val()).trim() : "";
        if (start && end) {
            if (start <= end) {
                f[dateKey] = ["between", [start, end]];
            }
        } else if (start) {
            f[dateKey] = [">=", start];
        } else if (end) {
            // between [end, end]: Frappe suma un dia al limite superior en
            // campos Datetime, por lo que incluye todo el dia final.
            f[dateKey] = ["between", [end, end]];
        }

        return f;
    }

    function showOverlay(show) {
        var overlayEl = document.getElementById("overlay");
        if (overlayEl) {
            overlayEl.style.display = show ? "block" : "none";
        }
    }

    var URL_EXPORT_EXCEL = "/api/method/qp_supplier_front.resources.collection_accounts.export.export_excel";

    function exportInvoicesToExcel() {
        var url = URL_EXPORT_EXCEL +
            "?filters=" + encodeURIComponent(JSON.stringify(fmtFilters())) +
            "&nocache=" + new Date().getTime();
        window.open(url, "_blank");
    }

    $("#export-document-excel").on("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        exportInvoicesToExcel();
    });

    $("#go-documenteme").on("click", function (event) {
        event.preventDefault();
        closeNav();
        var loader = document.getElementById("page-loader");
        if (loader) {
            loader.style.display = "flex";
        }
        setTimeout(function () {
            window.location.href = $(event.currentTarget).attr("href");
        }, 400);
    });

    function appendUniqueRows(accordion, html) {
        var $rows = $("<tbody>").html(html).children("tr");
        var skipDetail = false;

        $rows.each(function () {
            var $row = $(this);
            if ($row.hasClass("card-header")) {
                var rowId = $row.attr("data-row");
                skipDetail = false;
                if (rowId && accordion.children("tr.card-header").filter(function () {
                    return this.getAttribute("data-row") === rowId;
                }).length) {
                    skipDetail = true;
                    return;
                }
                accordion.append($row);
                return;
            }
            if (skipDetail) {
                skipDetail = false;
                return;
            }
            accordion.append($row);
        });
    }

    function atScrollBottom() {
        var doc = document.scrollingElement || document.documentElement;
        if (!doc) {
            return false;
        }
        var scrollTop = window.pageYOffset || doc.scrollTop || 0;
        var viewport = window.innerHeight || doc.clientHeight || 0;
        return (scrollTop + viewport) >= (doc.scrollHeight - 200);
    }

    function loadMore(isFilter) {
        var $accordion = $("#accordion");
        if ($accordion.length === 0) {
            return;
        }
        if (!isFilter && (loading || no_more || filterPending)) {
            return;
        }

        currentPage++;
        $("#no-more").hide();
        loading = true;
        $("#loading").show();

        var requestId = ++requestSeq;
        petition_get_data({
            page: currentPage,
            doctype: $accordion.data("doctype"),
            order_by: $accordion.data("order_by"),
            sort_field: $accordion.attr("data-sort-field") || "",
            sort_dir: $accordion.attr("data-sort-dir") || "",
            filters: JSON.stringify(fmtFilters())
        }, "qp_supplier_front.resources.collection_accounts.collection_invoices.render_more", function (response) {
            if (requestId !== requestSeq) {
                return;
            }
            loading = false;

            if (!response || response.status !== 200) {
                $("#loading").hide();
                frappe.msgprint(response && response.msg ? response.msg : "Error al cargar facturas");
                return;
            }

            if (!response.data || response.data.trim() === "") {
                no_more = true;
                $("#no-more").show();
                $("#loading").hide();
                return;
            }

            appendUniqueRows($accordion, response.data);
            $accordion.find('input[name="seleccion"]').prop("checked", false);
            updateBatchActionState();
            $("#loading").hide();
        });
    }

    function reloadList() {
        clearTimeout(debounceTimer);
        currentPage = -1;
        no_more = false;
        filterPending = false;
        $("#accordion").empty();
        $("#no-more").hide();
        loadMore(true);
    }

    var sortController = window.initListSorting ? window.initListSorting($("#accordion"), function () {
        reloadList();
    }) : null;

    function filter_init() {
        currentPage = -1;
        no_more = false;
        filterPending = true;
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(function () {
            filterPending = false;
            $("#accordion").empty();
            $("#no-more").hide();
            loadMore(true);
        }, 300);
    }

    // Fechas: maximo hoy y enlace min/max como documenteme.
    $("#start_date, #end_date").attr("max", today);
    $("#start_date").on("change", function () {
        var startDate = $(this).val();
        if (startDate) {
            $("#end_date").attr("min", startDate);
        } else {
            $("#end_date").removeAttr("min");
        }
    });
    $("#end_date").on("change", function () {
        var endDate = $(this).val();
        if (endDate) {
            $("#start_date").attr("max", endDate);
        } else {
            $("#start_date").attr("max", today);
        }
    });

    $(".ci-filter").on("input change", filter_init);

    $(window).on("scroll", function () {
        if (!loading && !no_more && !filterPending && atScrollBottom()) {
            loadMore(false);
        }
    });

    $("#refresh_filter_list").off("click").on("click", function () {
        if (sortController) {
            sortController.reset();
        }
        $(".ci-filter").not("select").val("");
        $("select.ci-filter").val("0");
        $("#start_date, #end_date").removeAttr("min");
        $("#start_date, #end_date").attr("max", today);
        filter_init();
    });

    // El detalle viene renderizado en el HTML (igual que documenteme); el
    // acordeon usa data-toggle="collapse". Quitar el handler delegado generico
    // (qp_supplier_front.js) ligado a filas de detalle para esta vista.
    $("#accordion").off("click", ".detail-row");
    $("#accordion").off("click", ".page-link");

    // Las facturas creadas en BC (BCC) se pueden marcar para asignarlas, pero
    // no deben volver a aprobarse ni rechazarse (igual que documenteme).
    function selectionHasBcInvoice() {
        return $('tbody input[name="seleccion"]:checked[data-state="BCC"]').length > 0;
    }

    function updateBatchActionState() {
        var hasBc = selectionHasBcInvoice();
        $("#approve-document").prop("disabled", hasBc);
        $("#reject-document").prop("disabled", hasBc);
    }

    $(document).on("change", 'tbody input[name="seleccion"]', function () {
        updateBatchActionState();
    });

    // =====================================================================
    // Asignacion manual (modal assign.html)
    // =====================================================================
    function setAssignUsersMessage(message) {
        $("#assign-user-list").html(
            '<div class="assign-user-empty">' + message + '</div>');
    }

    function loadAssignUsers() {
        setAssignUsersMessage("Cargando usuarios...");
        $("#assign-user-search").val("");

        petition_get_data({}, "qp_supplier_front.resources.collection_accounts.assign.get_users", function (response) {
            var users = response.data || [];
            if (!users.length) {
                setAssignUsersMessage("No hay usuarios disponibles");
                return;
            }

            var html = "";
            $.each(users, function (index, u) {
                var fullName = (u.first_name || "") + " " + (u.last_name || "");
                fullName = $.trim(fullName).replace(/\s+/g, " ");
                if (!fullName || fullName.indexOf(" ") === -1) {
                    fullName = u.name;
                }
                html += '<label class="assign-user-option">' +
                    '<input type="checkbox" name="assign-user" value="' + escapeHtml(u.name) + '">' +
                    '<span>' + escapeHtml(fullName) + '</span>' +
                    '</label>';
            });

            $("#assign-user-list").html(html);
        });
    }

    function getSelectedAssignUsers() {
        var users = [];
        $("#assign-user-list input[name=\"assign-user\"]:checked").each(function () {
            users.push($(this).val());
        });
        return users;
    }

    function getAssignUserNames(users) {
        var names = [];
        $("#assign-user-list input[name=\"assign-user\"]").each(function () {
            if (users.indexOf($(this).val()) !== -1) {
                names.push($(this).closest("label").find("span").text());
            }
        });
        return names;
    }

    $("#assign-user-search").on("input", function () {
        var term = $.trim($(this).val()).toLowerCase();
        $("#assign-user-list .assign-user-option").each(function () {
            var search = $(this).text().toLowerCase();
            $(this).toggle(!term || search.indexOf(term) !== -1);
        });
    });

    function openAssignModal(targetDoc) {
        assignTargetDoc = targetDoc;
        $("#assign_invoice_modal_label").text(targetDoc ? "Asignar Factura" : "Asignar Facturas");

        var doc_names = [];
        if (targetDoc) {
            doc_names.push(targetDoc);
        } else {
            var selected = $('tbody input[name="seleccion"]:checked');
            if (selected.length === 0) {
                frappe.msgprint("Seleccione al menos una factura");
                assignTargetDoc = null;
                return;
            }
            selected.each(function () {
                doc_names.push($(this).val());
            });
        }

        var $tbody = $("#assign-table-body");
        $tbody.empty();
        loadAssignUsers();

        petition_get_data({
            doc_names: JSON.stringify(doc_names)
        }, "qp_supplier_front.resources.collection_accounts.assign.get_document_data", function (response) {
            if (response && response.data && response.data.length > 0) {
                response.data.forEach(function (doc) {
                    $tbody.append(
                        "<tr><td>" + escapeHtml(doc.nvfac_nume || "") + "</td><td>" +
                        escapeHtml(doc.nvfac_orde || "") + "</td><td>" +
                        escapeHtml(doc.nvfac_rece || "") + "</td></tr>"
                    );
                });
            }
        });

        $("#assign_invoice_modal").modal("show");
    }

    $("#assign-document").on("click", function () {
        openAssignModal(null);
    });

    $(document).on("click", ".btn-control-assign", function (event) {
        event.stopPropagation();
        openAssignModal($(this).data("name"));
    });

    $("#confirm-assign").on("click", function () {
        var users = getSelectedAssignUsers();
        if (!users.length) {
            frappe.msgprint("Seleccione al menos un usuario para asignar");
            return;
        }

        var doc_names = [];
        var targetDoc = assignTargetDoc;
        if (targetDoc) {
            doc_names.push(targetDoc);
        } else {
            $('tbody input[name="seleccion"]:checked').each(function () {
                doc_names.push($(this).val());
            });
        }

        var assignedNames = getAssignUserNames(users);
        var assignedTitle = "Asignado a:\n" + assignedNames.map(function (name) {
            return "- " + name;
        }).join("\n");

        $("#confirm-assign").prop("disabled", true);
        $("#assign_invoice_modal").modal("hide");
        showOverlay(true);

        petition_get_data({
            doc_names: JSON.stringify(doc_names),
            users: JSON.stringify(users)
        }, "qp_supplier_front.resources.collection_accounts.assign.assign", function (response) {
            showOverlay(false);
            $("#confirm-assign").prop("disabled", false);
            frappe.msgprint(response && response.msg ? response.msg : "");
            if (response && response.status === 200) {
                if (targetDoc) {
                    var $btn = $('.btn-control-assign[data-name="' + targetDoc + '"]');
                    $btn.css("color", "#007bff");
                    $btn.attr("title", assignedTitle);
                } else {
                    $('tbody input[name="seleccion"]:checked').each(function () {
                        var $btn = $(this).closest("tr").find(".btn-control-assign");
                        $btn.css("color", "#007bff");
                        $btn.attr("title", assignedTitle);
                    });
                    $('tbody input[name="seleccion"]:checked').prop("checked", false);
                }
                updateBatchActionState();
            }
            assignTargetDoc = null;
        });
    });

    $("#assign_invoice_modal").on("hidden.bs.modal", function () {
        assignTargetDoc = null;
    });

    // =====================================================================
    // Aprobacion (con pre-validacion y confirmacion de violaciones)
    // =====================================================================
    $("#approve-document").on("click", function () {
        var selected = $('tbody input[name="seleccion"]:checked');
        if (selected.length === 0) {
            frappe.msgprint("Seleccione al menos una factura");
            return;
        }
        if (selectionHasBcInvoice()) {
            frappe.msgprint(createdInBackendMessage("aprobar"));
            return;
        }

        var doc_names = [];
        selected.each(function () {
            doc_names.push($(this).val());
        });

        var doApprove = function (force) {
            showOverlay(true);
            var args = {
                doc_names: JSON.stringify(doc_names)
            };
            if (force) {
                args.force = JSON.stringify(force);
            }

            petition_get_data(args, "qp_supplier_front.resources.collection_accounts.collection_invoices.approve", function (response) {
                showOverlay(false);
                frappe.msgprint(response.msg);
                if (response.status === 200) {
                    var approvedNames = ((response.data && response.data.approved) || []).map(function (item) {
                        return item.name;
                    });
                    var backendUsed = (response.data && response.data.backend) || documentemeBackend();
                    var badgeText = backendUsed === "GP" ? "Creada en GP" : "Creada en BC";
                    $('tbody input[name="seleccion"]:checked').each(function () {
                        var $row = $(this).closest("tr");
                        if (approvedNames.indexOf($(this).val()) !== -1) {
                            $row.find(".status-badge")
                                .removeClass("status-open status-ready status-cancelled status-progress status-default")
                                .addClass("status-default")
                                .text(badgeText);
                        }
                        $(this).prop("checked", false);
                    });
                    updateBatchActionState();
                }
                if (response.status === 200 || (response.data && (response.data.errors || []).length > 0)) {
                    reloadList();
                }
            });
        };

        petition_get_data({ doc_names: JSON.stringify(doc_names) },
            "qp_supplier_front.resources.collection_accounts.collection_invoices.validate",
            function (response) {
                if (response.status !== 200) {
                    frappe.msgprint(response.msg);
                    return;
                }
                var violations = (response.data && response.data.violations) || [];
                if (violations.length === 0) {
                    doApprove(false);
                    return;
                }

                var detail = violations.map(function (item) {
                    var html = "<li><strong>" + escapeHtml(item.nvfac_nume || "") + "</strong><ul>";
                    (item.violations || []).forEach(function (message) {
                        html += "<li>" + escapeHtml(message) + "</li>";
                    });
                    html += "</ul></li>";
                    return html;
                }).join("");

                frappe.confirm(
                    "Las siguientes facturas no cumplen las condiciones de aprobaci&oacute;n autom&aacute;tica:<br><ul>" + detail + "</ul>&iquest;Desea continuar con la aprobaci&oacute;n de todas las facturas seleccionadas?",
                    function () {
                        doApprove(true);
                    },
                    function () {
                        // Cancelar: la seleccion queda intacta.
                    }
                );
            });
    });

    // =====================================================================
    // Rechazo (sincrono, solo cambia el estado local)
    // =====================================================================
    $("#reject-document").on("click", function () {
        var selected = $('tbody input[name="seleccion"]:checked');
        if (selected.length === 0) {
            frappe.msgprint("Seleccione al menos una factura");
            return;
        }
        if (selectionHasBcInvoice()) {
            frappe.msgprint(createdInBackendMessage("rechazar"));
            return;
        }
        $("#reject_invoice_motive").modal("show");
    });

    $("#motive_text").on("input", function () {
        $("#confirm-reject").prop("disabled", $(this).val().trim() === "");
    });

    // =====================================================================
    // Notificaciones (modal del icono de la columna)
    // =====================================================================
    function formatNotificationDate(value) {
        if (!value) {
            return "";
        }
        var date = new Date(String(value).replace(" ", "T"));
        if (isNaN(date.getTime())) {
            return value;
        }
        var dd = ("0" + date.getDate()).slice(-2);
        var mm = ("0" + (date.getMonth() + 1)).slice(-2);
        var yyyy = date.getFullYear();
        var hh = ("0" + date.getHours()).slice(-2);
        var min = ("0" + date.getMinutes()).slice(-2);
        return dd + "/" + mm + "/" + yyyy + " " + hh + ":" + min;
    }

    function renderNotificationEntry(item) {
        var urgent = item.notification_type === "ErrorUrgente";
        var meta = urgent
            ? { label: "Error urgente", color: "#dc3545", icon: "error" }
            : { label: "Alerta", color: "#ff8c00", icon: "warning" };
        var resolved = item.status !== "Abierta";
        var color = resolved ? "#6c757d" : meta.color;
        var statusLabel = resolved ? "Resuelta" : "Abierta";
        var icon = resolved ? "check_circle" : meta.icon;
        return "<div class=\"ci-notification-entry\">" +
            "<span class=\"ci-notification-dot\" style=\"border-color:" + color + "\">" +
            "<span class=\"material-symbols-outlined\" style=\"color:" + color + "\">" + icon + "</span>" +
            "</span>" +
            "<div style=\"font-size:13px\">" +
            "<div style=\"color:#333;font-weight:bold;font-size:12px;margin-bottom:2px\">" +
                escapeHtml(meta.label) +
                " <span style=\"font-size:11px;color:#8a9099;font-weight:normal\">&middot; " +
                    formatNotificationDate(item.notification_date) + "</span>" +
                " <span style=\"font-size:11px;color:#8a9099;font-weight:normal\">(" +
                    escapeHtml(statusLabel) + ")</span>" +
            "</div>" +
            "<div style=\"color:#444;white-space:pre-wrap;word-break:break-word\">" +
                escapeHtml(item.notification_message) + "</div>" +
            "</div></div>";
    }

    function renderAlertList(alerts) {
        var $el = $("#ci-notification-alerts");
        $el.empty();
        if (!alerts || alerts.length === 0) {
            $el.html("<div style=\"color:#8a9099;font-size:12px;text-align:center;padding:12px\">Sin alertas abiertas.</div>");
            return;
        }
        var html = "";
        alerts.forEach(function (item) {
            html += renderNotificationEntry(item);
        });
        $el.html(html);
    }

    function renderHistoryList(history) {
        var $el = $("#ci-notification-history");
        $el.empty();
        if (!history || history.length === 0) {
            $el.html("<div style=\"color:#8a9099;font-size:12px;text-align:center;padding:12px\">Sin historial.</div>");
            return;
        }
        var html = "";
        history.forEach(function (item) {
            html += renderNotificationEntry(item);
        });
        $el.html(html);
    }

    $(".btn-control-alert").off("click");
    $(document).on("click", ".btn-control-alert", function (event) {
        event.stopPropagation();
        var docName = $(this).data("name");
        $("#ci-notification-alerts").html("<div style=\"color:#8a9099;font-size:12px;text-align:center;padding:12px\">Cargando...</div>");
        $("#ci-notification-history").html("<div style=\"color:#8a9099;font-size:12px;text-align:center;padding:12px\">Cargando...</div>");
        $("#ci_notifications_modal").modal("show");

        petition_get_data({
            doc_name: docName
        }, "qp_supplier_front.resources.collection_accounts.collection_invoices.get_notifications", function (response) {
            if (!response || response.status !== 200) {
                $("#ci-notification-history").html("<div style=\"color:#dc3545;font-size:12px;text-align:center;padding:12px\">" +
                    escapeHtml((response && response.msg) || "Error al obtener notificaciones") + "</div>");
                return;
            }
            var data = response.data || {};
            renderAlertList(data.alerts);
            renderHistoryList(data.history);
        });
    });

    $("#ci_notifications_modal").on("hidden.bs.modal", function () {
        $("#ci-notification-alerts").empty();
        $("#ci-notification-history").empty();
    });

    // =====================================================================
    // Comentarios / observaciones (modal timeline.html)
    // =====================================================================
    var timelineDocName = null;

    function renderCommentList(entries) {
        var $list = $("#timeline-list");
        $list.empty();
        if (!entries || entries.length === 0) {
            $list.html("<div style=\"color:#8a9099;font-size:12px;text-align:center;padding:12px\">Sin comentarios.</div>");
            return;
        }
        var html = "";
        entries.forEach(function (entry) {
            html += "<div class=\"timeline-entry\">" +
                "<span class=\"timeline-dot\" style=\"border-color:#28a745\">" +
                "<span class=\"material-symbols-outlined\" style=\"color:#28a745\">comment</span>" +
                "</span>" +
                "<div style=\"font-size:13px\">" +
                "<div style=\"color:#333;font-weight:bold;font-size:12px;margin-bottom:2px\">" +
                    escapeHtml(entry.entry_by || "") +
                    " <span style=\"color:#8a9099;font-weight:normal\">&middot; " +
                    formatNotificationDate(entry.entry_date) + "</span>" +
                "</div>" +
                "<div style=\"color:#444;white-space:pre-wrap;word-break:break-word\">" +
                    escapeHtml(entry.message || "") + "</div>" +
                "</div></div>";
        });
        $list.html(html);
    }

    function updateCommentButton(docName, hasUnread) {
        var $btn = $('.btn-control-timeline[data-name="' + docName + '"]');
        if ($btn.length) {
            $btn.css("color", hasUnread ? "#004D90" : "#6c757d");
        }
    }

    function loadConversation(docName, callback) {
        petition_get_data({
            doc_name: docName
        }, "qp_supplier_front.resources.collection_accounts.comments.get_conversation", function (response) {
            if (response.status === 200) {
                var data = response.data || {};
                renderCommentList(data.comments);
                var unread = data.unread_count || 0;
                $("#timeline_unread_hint").text(
                    unread > 0 ? unread + " comentario(s) sin leer" : ""
                );
                updateCommentButton(docName, false);
            } else {
                frappe.msgprint(response.msg || "Error al obtener la conversaci\u00f3n");
            }
            if (callback) {
                callback();
            }
        });
    }

    function markConversationRead(docName) {
        petition_get_data({
            doc_name: docName
        }, "qp_supplier_front.resources.collection_accounts.comments.mark_conversation_read", function (response) {
            if (response.status === 200) {
                var unread = (response.data && response.data.unread_count > 0)
                    ? response.data.unread_count
                    : 0;
                $("#timeline_unread_hint").text(unread > 0 ? unread + " comentario(s) sin leer" : "");
                updateCommentButton(docName, unread > 0);
            }
        });
    }

    $(document).on("click", ".btn-control-timeline", function (event) {
        event.stopPropagation();
        timelineDocName = $(this).data("name");
        $("#timeline_comment_text").val("");
        $("#confirm-timeline-comment").prop("disabled", true);
        $("#timeline_unread_hint").text("");
        loadConversation(timelineDocName, function () {
            $("#timeline_invoice_modal").modal("show");
            markConversationRead(timelineDocName);
        });
    });

    $("#timeline_comment_text").on("input", function () {
        $("#confirm-timeline-comment").prop(
            "disabled",
            String($(this).val() || "").trim() === ""
        );
    });

    $("#timeline_invoice_modal").off("click", "#confirm-timeline-comment");
    $("#confirm-timeline-comment").on("click", function () {
        var comment = String($("#timeline_comment_text").val() || "").trim();
        if (!timelineDocName || !comment) {
            return;
        }
        $("#confirm-timeline-comment").prop("disabled", true);

        petition_get_data({
            doc_name: timelineDocName,
            comment: comment
        }, "qp_supplier_front.resources.collection_accounts.comments.add_comment", function (response) {
            if (response.status === 200) {
                $("#timeline_comment_text").val("");
                renderCommentList(response.data);
                updateCommentButton(timelineDocName, false);
            } else {
                $("#confirm-timeline-comment").prop("disabled", false);
                frappe.msgprint(response.msg || "Error al agregar comentario");
            }
        });
    });

    $("#timeline_invoice_modal").on("hidden.bs.modal", function () {
        timelineDocName = null;
    });

    // =====================================================================
    // Observaciones en lote (misma observacion a las facturas seleccionadas)
    // =====================================================================
    var batchObservationDocNames = [];

    function updateBatchObservationButton() {
        var hasText = String($("#batch_observations_text").val() || "").trim() !== "";
        $("#confirm-batch-observations").prop(
            "disabled", !hasText || batchObservationDocNames.length === 0
        );
    }

    $("#observations-document").on("click", function () {
        var selected = $('tbody input[name="seleccion"]:checked');
        if (selected.length === 0) {
            frappe.msgprint("Seleccione al menos una factura");
            return;
        }
        batchObservationDocNames = [];
        selected.each(function () {
            batchObservationDocNames.push($(this).val());
        });
        $("#batch_observations_text").val("");
        $("#batch_observations_count").text(
            batchObservationDocNames.length + " factura(s) seleccionada(s)"
        );
        $("#confirm-batch-observations").prop("disabled", true);
        $("#batch_observations_modal").modal("show");
    });

    $("#batch_observations_text").on("input", function () {
        updateBatchObservationButton();
    });

    $("#confirm-batch-observations").on("click", function () {
        var comment = String($("#batch_observations_text").val() || "").trim();
        if (!batchObservationDocNames.length || !comment) {
            return;
        }
        $("#confirm-batch-observations").prop("disabled", true);

        petition_get_data({
            doc_names: JSON.stringify(batchObservationDocNames),
            comment: comment
        }, "qp_supplier_front.resources.collection_accounts.comments.add_batch_comment", function (response) {
            if (response.status === 200) {
                $("#batch_observations_text").val("");
                $("#batch_observations_modal").modal("hide");
                frappe.msgprint(response.msg || "Observaciones agregadas correctamente");
                reloadList();
            } else {
                updateBatchObservationButton();
                frappe.msgprint(response.msg || "Error al agregar observaciones");
            }
        });
    });

    $("#batch_observations_modal").on("hidden.bs.modal", function () {
        batchObservationDocNames = [];
        $("#batch_observations_text").val("");
        $("#batch_observations_count").text("");
        $("#confirm-batch-observations").prop("disabled", true);
    });

    // =====================================================================
    // Descarga / carga de documentos de la factura
    // =====================================================================
    var URL_ATTACHMENT_STATUS = "qp_supplier_front.resources.collection_accounts.attachments.get_attachments";
    var URL_ADD_ATTACHMENT = "qp_supplier_front.resources.collection_accounts.attachments.add_attachment";
    var uploadAttachmentDoc = null;
    var uploadAttachmentFile = null;

    function openInvoiceDownload(name, nvfacNume) {
        var url = "/api/method/qp_supplier_front.resources.collection_accounts.collection_invoices.download_files";
        var noCacheUrl = url + "?nocache=" + new Date().getTime() +
                         "&doc_name=" + encodeURIComponent(name) +
                         "&invoice_number=" + encodeURIComponent(nvfacNume);
        window.open(noCacheUrl, "_blank");
    }

    function renderUploadCurrentFiles(attachments) {
        var $wrapper = $("#upload_invoice_file_current_wrapper");
        var $list = $("#upload_invoice_file_current");
        var rows = attachments || [];
        $list.empty();
        if (!rows.length) {
            $wrapper.hide();
            return;
        }
        rows.forEach(function (file) {
            var label = file.file_name || "documento";
            var type = file.file_type ? " (" + file.file_type + ")" : "";
            if (file.file_url) {
                $list.append($("<a>")
                    .attr("href", file.file_url)
                    .attr("target", "_blank")
                    .attr("rel", "noopener")
                    .text(label + type)
                    .css({
                        display: "block",
                        fontSize: "12px",
                        color: "#004D90",
                        textDecoration: "none"
                    }));
            } else {
                $list.append($("<span>")
                    .text(label + type)
                    .css({ display: "block", fontSize: "12px", color: "#444" }));
            }
        });
        $wrapper.show();
    }

    function resetUploadFileInput() {
        uploadAttachmentFile = null;
        $("#upload_invoice_file_input").val("");
        $("#upload_invoice_file_name").text("");
        $("#upload_invoice_file_clear").hide();
        $("#upload_invoice_file_submit").prop("disabled", true);
    }

    function openUploadAttachmentModal(name, nvfacNume, attachments) {
        uploadAttachmentDoc = name;
        resetUploadFileInput();
        $("#upload_invoice_file_error").hide().text("");
        $("#upload-invoice-file-context").html(
            "Factura <strong>" + escapeHtml(nvfacNume) + "</strong>. " +
            "No hay documentos descargables; cargue el archivo."
        );
        renderUploadCurrentFiles(attachments);
        $("#upload_invoice_file_modal").modal("show");
    }

    function uploadPublicFile(file) {
        return new Promise(function (resolve, reject) {
            if (!file) {
                resolve(null);
                return;
            }
            var formData = new FormData();
            formData.append("file", file);
            formData.append("is_private", "0");
            fetch("/api/method/upload_file", {
                method: "POST",
                body: formData,
                headers: {
                    "X-Frappe-CSRF-Token": frappe.csrf_token
                }
            }).then(function (response) {
                if (!response.ok) {
                    throw new Error("upload_failed");
                }
                return response.json();
            }).then(function (data) {
                var message = (data && data.message) || {};
                resolve({
                    file_id: message.name || "",
                    file_url: message.file_url || "",
                    file_name: message.file_name || file.name
                });
            }).catch(reject);
        });
    }

    $(document).on("click", ".btn-control-download", function (event) {
        event.stopPropagation();
        var name = $(this).data("name");
        var nvfacNume = $(this).data("nvfac-nume") || name;
        petition_get_data({ doc_name: name }, URL_ATTACHMENT_STATUS, function (response) {
            if (response && response.status === 200 && response.data) {
                if (response.data.has_downloadable) {
                    openInvoiceDownload(name, nvfacNume);
                } else {
                    openUploadAttachmentModal(
                        name, nvfacNume, response.data.attachments || []);
                }
                return;
            }
            openInvoiceDownload(name, nvfacNume);
        });
    });

    $("#upload_invoice_file_trigger").on("click", function (event) {
        event.preventDefault();
        $("#upload_invoice_file_input").trigger("click");
    });

    $("#upload_invoice_file_clear").on("click", function (event) {
        event.preventDefault();
        resetUploadFileInput();
    });

    $("#upload_invoice_file_input").on("change", function () {
        uploadAttachmentFile = (this.files && this.files[0]) || null;
        $("#upload_invoice_file_name").text(
            uploadAttachmentFile ? uploadAttachmentFile.name : "");
        $("#upload_invoice_file_clear").toggle(!!uploadAttachmentFile);
        $("#upload_invoice_file_submit").prop("disabled", !uploadAttachmentFile);
    });

    $("#upload_invoice_file_submit").on("click", function () {
        if (!uploadAttachmentDoc || !uploadAttachmentFile) {
            return;
        }
        var $button = $(this);
        $button.prop("disabled", true);
        $("#upload_invoice_file_error").hide().text("");
        uploadPublicFile(uploadAttachmentFile).then(function (uploaded) {
            if (!uploaded || !uploaded.file_url) {
                throw new Error("upload_failed");
            }
            petition_get_data({
                doc_name: uploadAttachmentDoc,
                file_id: uploaded.file_id,
                file_url: uploaded.file_url,
                file_name: uploaded.file_name
            }, URL_ADD_ATTACHMENT, function (response) {
                if (!response || response.status !== 200) {
                    $("#upload_invoice_file_error")
                        .text((response && response.msg) || "No se pudo guardar el archivo.")
                        .show();
                    $button.prop("disabled", false);
                    return;
                }
                $("#upload_invoice_file_modal").modal("hide");
                frappe.msgprint({
                    title: "Listo",
                    message: "El documento se carg\u00f3 correctamente.",
                    indicator: "green"
                });
                reloadList();
            });
        }).catch(function () {
            $("#upload_invoice_file_error")
                .text("No se pudo subir el archivo.")
                .show();
            $button.prop("disabled", false);
        });
    });

    $("#confirm-reject").on("click", function () {
        var doc_names = [];
        $('tbody input[name="seleccion"]:checked').each(function () {
            doc_names.push($(this).val());
        });
        var motive = $("#motive_text").val().trim();
        var is_invoice_error = $("#is_invoice_error").is(":checked");

        $("#motive_text").val("");
        $("#is_invoice_error").prop("checked", false);
        $("#confirm-reject").prop("disabled", true);
        $("#reject_invoice_motive").modal("hide");

        showOverlay(true);
        petition_get_data({
            doc_names: JSON.stringify(doc_names),
            motive: motive,
            is_invoice_error: JSON.stringify(is_invoice_error)
        }, "qp_supplier_front.resources.collection_accounts.collection_invoices.reject", function (response) {
            showOverlay(false);
            frappe.msgprint(response.msg);
            if (response.status === 200) {
                reloadList();
            }
        });
    });

});
