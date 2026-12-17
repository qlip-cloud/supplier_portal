// Interceptar asignaciones programáticas mediante jQuery .val()
(function($) {
    if ($ && $.fn && $.fn.val) {
        const originalVal = $.fn.val;
        $.fn.val = function(value) {
            if (arguments.length > 0 && typeof value === 'string') {
                if (this.is('input[type="text"], input:not([type]), textarea') && this.closest('.form-estandar').length > 0 && !this.hasClass('no-uppercase')) {
                    value = value.toUpperCase();
                }
            }
            return originalVal.apply(this, arguments);
        };
    }
})(window.jQuery);

// Interceptor global de eventos input (escritura y pegado) preservando la posición del cursor
$(document).on('input', '.form-estandar input[type="text"], .form-estandar input:not([type]), .form-estandar textarea', function () {
    if (!$(this).hasClass('no-uppercase')) {
        const start = this.selectionStart;
        const end = this.selectionEnd;
        const originalVal = this.value;
        if (originalVal) {
            const upperVal = originalVal.toUpperCase();
            if (originalVal !== upperVal) {
                this.value = upperVal;
                if (start !== null && end !== null) {
                    this.setSelectionRange(start, end);
                }
            }
        }
    }
});

function formatColombianCurrency(digits) {
    let clean = digits.replace(/\D/g, '');
    if (clean.length === 0) return '';
    let num = parseInt(clean, 10) / 100;
    return new Intl.NumberFormat('es-CO', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
    }).format(num);
}

function openNav() {
    document.getElementById("mySidenav").style.width = "250px";
    document.getElementById("overlay").style.display = "block";
}

function closeNav() {
    document.getElementById("mySidenav").style.width = "0";
    document.getElementById("overlay").style.display = "none";
}

// Ordenamiento generico de tablas con encabezados th[data-sort-field].
// Estado en el tbody: data-sort-field / data-sort-dir (vacio = orden por
// defecto). Ciclo por columna: asc -> desc -> sin orden (default).
function initListSorting($accordion, onChange) {
    if (!$accordion || !$accordion.length) {
        return null;
    }

    var $headers = $accordion.closest("table").find("thead th[data-sort-field]");
    if (!$headers.length) {
        return null;
    }

    function current() {
        return {
            field: $accordion.attr("data-sort-field") || "",
            dir: $accordion.attr("data-sort-dir") || ""
        };
    }

    function render() {
        var state = current();
        $headers.each(function () {
            var $th = $(this);
            var active = state.field === $th.attr("data-sort-field");
            var direction = active ? state.dir : "";
            $th.removeClass("sort-asc sort-desc");
            if (direction === "asc") {
                $th.addClass("sort-asc").attr("aria-sort", "ascending");
            } else if (direction === "desc") {
                $th.addClass("sort-desc").attr("aria-sort", "descending");
            } else {
                $th.attr("aria-sort", "none");
            }
        });
    }

    function setSort(field, dir) {
        if (field && (dir === "asc" || dir === "desc")) {
            $accordion.attr("data-sort-field", field);
            $accordion.attr("data-sort-dir", dir);
        } else {
            $accordion.removeAttr("data-sort-field");
            $accordion.removeAttr("data-sort-dir");
        }
        render();
    }

    function toggle(field) {
        if (!field) {
            return;
        }
        var state = current();
        if (state.field !== field) {
            setSort(field, "asc");
        } else if (state.dir === "asc") {
            setSort(field, "desc");
        } else {
            setSort("", "");
        }
        if (onChange) {
            onChange(current());
        }
    }

    $headers.on("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        toggle($(this).attr("data-sort-field"));
    });
    $headers.on("keydown", function (event) {
        if (event.key === "Enter" || event.key === " " ||
            event.keyCode === 13 || event.keyCode === 32) {
            event.preventDefault();
            event.stopPropagation();
            toggle($(this).attr("data-sort-field"));
        }
    });

    render();
    var controller = {
        current: current,
        set: setSort,
        reset: function () {
            setSort("", "");
        },
        toggle: toggle
    };
    $accordion.data("sortController", controller);
    return controller;
}
window.initListSorting = initListSorting;



$(document).ready(function () {
    let currentPage = 0;
    let loading = false;
    let no_more = false;
    var debounceTimer;
    // Secuencia de peticiones para descartar respuestas obsoletas
    // (filtro/scroll solapados) que duplicaban filas en el acordeon.
    let requestSeq = 0;
    // Mientras el filtro espera su debounce, se bloquea la carga por scroll.
    let filterPending = false;
    const today = new Date().toISOString().split("T")[0];

    if ($("#page-rfq").length) {
        $("#page-rfq .sidebar-column.col-sm-2, #page-rfq .page-breadcrumbs").remove();
    }

    // Formatear valores numéricos existentes al cargar la página
    $('.floating-input.number').each(function () {
        let val = $(this).val();
        if (val) {
            let num = parseFloat(val.replace(',', '.'));
            if (!isNaN(num)) {
                let cents = Math.round(num * 100);
                let formatted = formatColombianCurrency(cents.toString());
                $(this).val(formatted);
            }
        }
    });

    $('.floating-input.number').on('input', function () {
        let input = this;
        let originalVal = input.value;
        let start = input.selectionStart;
        
        // Contar cuántos dígitos hay antes del cursor
        let digitsBeforeCursor = originalVal.substring(0, start).replace(/\D/g, '').length;
        
        // Formatear el valor completo
        let digits = originalVal.replace(/\D/g, '');
        let formatted = formatColombianCurrency(digits);
        input.value = formatted;
        
        // Encontrar la nueva posición del cursor
        let newCursor = 0;
        let digitsSeen = 0;
        for (let i = 0; i < formatted.length; i++) {
            if (/\d/.test(formatted[i])) {
                digitsSeen++;
            }
            newCursor = i + 1;
            if (digitsSeen === digitsBeforeCursor) {
                break;
            }
        }
        
        // Restaurar posición de cursor
        if (formatted.length > 0) {
            input.setSelectionRange(newCursor, newCursor);
        }
    });

    $("#accordion").on("click", ".page-link", function () {

        if (loading == false) {
            let activeElement = $('.page-item.active');

            activeElement.removeClass('active');

            $(this).css({ 'background-color': "#EEF0F2" });

            loading = true

            var nav = $(this).closest('nav');

            let action = $(nav.data("reference"));

            let page = $(this).data("page")

            let target = $(action).data("target")

            let url = `qp_supplier_front.resources.utils.pagination.render_detail`;

            let data = {
                "key": $(action).data("key"),
                "parent_doctype": $(action).data("parent-doctype"),
                "doctype": $(action).data("doctype"),
                "name": $(action).data("name"),
                page
            }

            let callresponse = (response) => {

                loading = false

                if (!response.data || response.data.trim() === "") {

                    return;
                }

                $(target).html(response.data);

            }


            petition_get_data(data, url, callresponse)
        } else {
            showPopup()
        }
    });



    // Establecer la fecha máxima inicial
    $("#start_date, #end_date").attr("max", today);

    // Cuando cambia la fecha de inicio
    $("#start_date").on("change", function () {
        const startDate = $(this).val();
        $("#end_date").attr("min", startDate);
    });

    // Cuando cambia la fecha de fin
    $("#end_date").on("change", function () {
        const endDate = $(this).val();
        $("#start_date").attr("max", endDate);
    });

    $(".filter-list").on("input", function () {

        filter_init()

    })

    $("#refresh_filter_list").on("click", function () {
        var sortController = $("#accordion").data("sortController");
        if (sortController) {
            sortController.reset();
        }
        $(".filter-list").not("select").val("")
        $(".filter-list.filter-check").val("0")
        $(".filter-list.date").removeAttr("min").removeAttr("max");
        $("select.filter-list").val("0");

        filter_init()
    })

    $("#accordion").on("click", ".detail-row", function () {
                    console.log("loading", loading)

        if (loading == false) {
            let target = $(this).data("target");

            $(target).collapse('toggle');
            if ($(this).hasClass("empty-data")) {

                loading = true;

                let url = `qp_supplier_front.resources.utils.pagination.render_detail`;

                let data = {
                    "key": $(this).data("key"),
                    "parent_doctype": $(this).data("parent-doctype"),
                    "doctype": $(this).data("doctype"),
                    "name": $(this).data("name")
                }

                let callresponse = (response) => {
                    loading = false;
                    if (!response.data || response.data.trim() === "") {
                        return;
                    }

                    $(this).removeClass("empty-data")


                    $(target).html(response.data);


                }

                petition_get_data(data, url, callresponse)
            }
        } else {
            showPopup()
        }
    })


    function atScrollBottom(el) {
        // Devuelve true si el elemento (o el documento) esta cerca del final.
        var threshold = 200;

        if (!el || el === document || el === window) {
            var doc = document.scrollingElement || document.documentElement;
            if (!doc) {
                return false;
            }
            var scrollTop = window.pageYOffset || doc.scrollTop || 0;
            var viewport = window.innerHeight || doc.clientHeight || 0;
            return (scrollTop + viewport) >= (doc.scrollHeight - threshold);
        }

        if (!el.scrollHeight || el.scrollHeight <= el.clientHeight) {
            return false;
        }

        return (el.scrollTop + el.clientHeight) >= (el.scrollHeight - threshold);
    }

    function onAnyScroll(event) {
        // Ignora eventos mientras hay una carga en curso, ya no hay datos o
        // el filtro esta esperando su debounce, para no disparar el popup de
        // "peticion en curso" ni pedir la misma pagina dos veces.
        if (loading || no_more || filterPending) {
            return;
        }

        var target = event ? event.target : null;

        if (atScrollBottom(target) ||
            atScrollBottom(document.scrollingElement || document.documentElement)) {
            loadMoreInvoices();
        }
    }

    function bindInfiniteScroll() {
        // Escucha el scroll de la ventana Y el de cualquier contenedor interno
        // (capture phase): algunas vistas scrollean en un div, no en window.
        if ($("#accordion").length === 0) {
            return;
        }
        // collection tiene su propio paginador contra render_more.
        if ($("#accordion").data("key") === "purchase_invoice_collection") {
            return;
        }

        $(window).off('scroll', onAnyScroll).on('scroll', onAnyScroll);
        document.removeEventListener('scroll', onAnyScroll, true);
        document.addEventListener('scroll', onAnyScroll, true);
    }

    bindInfiniteScroll();

    // Inserta solo las filas cuya cabecera (data-row) no exista ya en el
    // acordeon. Evita duplicados cuando llegan respuestas solapadas del
    // filtro o del scroll; cada cabecera arrastra su fila de detalle.
    function appendUniqueRows(accordion, html) {
        var $rows = $("<tbody>").html(html).children("tr");
        var skipDetail = false;

        $rows.each(function () {
            var $row = $(this);

            if ($row.hasClass("card-header")) {
                var rowId = $row.attr("data-row");
                skipDetail = false;

                if (rowId && accordion.children('tr.card-header').filter(function () {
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

    function loadMoreInvoices(is_filter = false) {

        let accordion = $("#accordion");

        if (accordion.length === 0) {
            return;
        }

        if ($("#no-load").length === 0) {



            if (is_filter || (loading == false && no_more == false)) {

                currentPage++;

                $("#no-more").hide()

                loading = true;

                $("#loading").show()

                let supplier_id = $("#supplier_id").val();

                let url = `qp_supplier_front.resources.utils.pagination.render_pagination`;
                let filters = getValidInputs();

                // Identifica esta peticion; si otra la reemplaza antes de que
                // responda, su respuesta se descarta.
                let requestId = ++requestSeq;

                let data = {
                    'page': currentPage,
                    "key": accordion.data("key"),
                    "doctype": accordion.data("doctype"),
                    "doctype_detail": accordion.data("doctype_detail"),
                    "order_by": accordion.data("order_by"),
                    "sort_field": accordion.attr("data-sort-field") || "",
                    "sort_dir": accordion.attr("data-sort-dir") || "",
                    "date_key": accordion.data("date_key"),
                    supplier_id,
                    filters
                }

                let callresponse = (response) => {
                    // Respuesta obsoleta: otro filtro/carga ya tomo el control.
                    if (requestId !== requestSeq) {
                        return;
                    }

                    loading = false;

                    if (!response || !response.data || response.data.trim() === "") {
                        // No more data to load
                        $(window).off('scroll');
                        no_more = true;
                        $("#no-more").show()
                        $("#loading").hide()

                        return;
                    }

                    appendUniqueRows(accordion, response.data);

                    $("#loading").hide()

                }

                petition_get_data(data, url, callresponse)

            } else {
                showPopup()
            }

        }
    }
    function filter_init() {
        currentPage = -1;
        no_more = false;
        filterPending = true;
        let accordion = $("#accordion");

        $(window).off('scroll');
        bindInfiniteScroll();

        clearTimeout(debounceTimer);

        debounceTimer = setTimeout(function () {
            filterPending = false;
            $('#accordion tr:not(.selected)').remove();

            loadMoreInvoices(true)
            
        }, 300);
    }

    window.loadMoreInvoices = loadMoreInvoices;
    window.filter_init = filter_init;
});



function getValidInputs() {
    var inputs = {};

    let $start_date = $("#start_date")
    let $end_date = $("#end_date")
    let date_key = $start_date.data("date_key")
    let start_date = $start_date.val() ? $start_date.val().trim() : ""
    let end_date = $end_date.val() ? $end_date.val().trim() : ""

    if (date_key) {
        if (start_date && end_date) {
            if (start_date <= end_date) {
                inputs[date_key] = ["between", [start_date, end_date]]
            }
        } else if (start_date) {
            inputs[date_key] = [">=", start_date]
        } else if (end_date) {
            // between [end, end]: Frappe suma un dia al limite superior en
            // campos Datetime, por lo que incluye todo el dia final.
            inputs[date_key] = ["between", [end_date, end_date]]
        }
    }

    $('.filter-list').each(function () {
        var $input = $(this);
        var id = $input.attr('id');
        var value = $input.val() ? $input.val().trim() : null

        // Verifica si el input es válido
        if ($input.is('select') && value === '0') {
            return; // Salta este input si es un select con valor 0
        }

        if (value) {
            if ($input.hasClass("date")) { // Solo agrega si el valor no está vacío
                return;
            }
            // filter-contains busca coincidencias en cualquier parte del texto
            // (p. ej. nombre del proveedor); el resto mantiene la busqueda
            // por prefijo historica.
            if ($input.hasClass("filter-contains")) {
                inputs[id] = ["like", `%${value}%`];
                return;
            }
            // Solo agrega si el valor no está vacío
            inputs[id] = ["like", `${value}%`];
        }
    });

    let filterNotIn = [];

    $('.filter-notin').each(function () {
        
        var $input = $(this);
        var value = $input.val() ? $input.val().trim() : null
        

        if (value) {

            filterNotIn.push(`${value}`);
        }

    });

    if (filterNotIn.length > 0){
        inputs["name"] = ["Not In", filterNotIn];
    }

    return inputs;
}


function showPopup() {
    $('#popup-sync').fadeIn(500).delay(2000).fadeOut(500);
}

$('.sidebar-menu').on('click', function () {
    if ($(this).hasClass('sidebar-no-sync')) return;
    closeNav();
    $('#syncModal').modal('show');
});