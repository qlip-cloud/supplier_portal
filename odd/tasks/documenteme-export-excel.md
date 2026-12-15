# documenteme-export-excel

Objetivo: permitir descargar un Excel de las facturas visibles en la vista documenteme (`www/monitor/documenteme`) con las mismas columnas/titulos de la vista mas "Procesada en qlip" (`arrived_final`), respetando permisos y filtros; los administradores pueden incluir opcionalmente las lineas `arrived_final=1` que no aparecen en la vista. Incluye fix del filtro de fechas y saneamiento de filtros en lista y export.

Branch: `feat/documenteme-export-excel` (desde `develop-documenteme`).
Delivery: work-unit commits en la feature branch. Tests: `env/bin/python -m pytest <archivo> -q`.

## Specs

- S1. Exportar un `.xlsx` con las columnas de la vista en el mismo orden y con los mismos titulos: NIT, Proveedor, Tipo Doc., Factura Proveedor, Factura Interna, Fecha, Orden de compra, Recepcion, Subtotal, IVA, Total, Estado, y la columna adicional "Procesada en qlip".
- S2. Solo se exportan las facturas (`qp_SP_DocumentDetail`) que el usuario tiene permitido ver: mismo filtro `get_assigned_sync_lines_filters` que la lista (Administrator/Administrador Documenteme ven todo; Compras/Sede solo las asignadas).
- S3. El export aplica los filtros activos de la vista (NIT, nombre de proveedor, factura, tipo de documento, fechas, estado) y devuelve todas las filas que cumplen los filtros, no solo la pagina visible de 15.
- S4. "Procesada en qlip" vale "Sí" si la `qp_SP_DocumentSyncLine` ligada por `document_sync_line` NO tiene `arrived_final` marcado (0/vacio: se proceso en qlip); "No" si `arrived_final=1` (llego final desde documenteme / se proceso externamente).
- S5. Si el usuario es Administrator o Administrador Documenteme, antes de exportar se le consulta (modal con botones explícitos "Sí" y "No"; el cierre del modal no exporta) si quiere incluir las lineas con `arrived_final=1` que no tienen detalle y por eso no aparecen en la vista. El mensaje no menciona "(Procesada en qlip)". Para Compras/Sede la inclusion no se permite y el servidor la fuerza a `False` aunque el cliente la pida.
- S6. Las lineas extra `arrived_final=1` (sin detalle existente) se exportan con NIT, Proveedor, Tipo Doc., Factura Proveedor, Fecha, Orden de compra, Recepcion, Subtotal, IVA, Total y Estado tomados de la sync line; Factura Interna vacia; "Procesada en qlip" = "No" (procesada externamente). Los mismos filtros aplican sobre la sync line. Se excluyen las lineas que ya tienen `qp_SP_DocumentDetail` (por `document_sync_line` o por `{nvpro_ndoc}:{nvfac_nume}`).
- S7. El filtro de fechas de la vista (`getValidInputs`) funciona con: ambas fechas (`between`), solo inicio (`>=`), solo fin (`between [end, end]`, inclusivo en Datetime) y rango invalido (se omite). El fix aplica a lista y export.
- S8. El servidor sanea los filtros de documenteme en la lista (`render_pagination`) y en el export: solo acepta los campos `nvpro_ndoc`, `nvpro_nomb`, `nvfac_nume`, `nvtip_docu`, `nvfac_esta`, `nvfac_fech` y los operadores `like`, `between`, `>=`, `<=` con valores validos; ignora claves/operadores/valores invalidos. El filtro de acceso se aplica siempre despues e independientemente.
- S9. No existe contexto `?supplier=` en documenteme: `get_context` de documenteme deja de leer/aplicar `supplier` y el endpoint de export no acepta `supplier_id`.
- S10. La descarga usa el patron de Frappe (`frappe.local.response.filename/filecontent/type="download"`) con `openpyxl` (instalado en el bench), nombre `.xlsx` con timestamp. Compatible Python 3.6.
- S11. No se altera el comportamiento de las otras vistas: la sanitizacion de filtros es solo para `qp_SP_DocumentDetail` y el fix de fechas mantiene la funcionalidad previa. El Excel escapa textos que empiezan con `=`, `+`, `-`, `@` para evitar formulas.

## Tasks

- T1. Nucleo de saneamiento de filtros + integracion en lista + fix de fechas JS + tests. Spec: S3,S7,S8,S11. Route: inline. Status: done (RED: ModuleNotFoundError; GREEN: filter_sanitize 8, pagination_filters 3; JS date validado con harness Node). Commit 9372970.
- T2. Nucleo de filas/Excel + servicio de recoleccion (permisos, filtros, arrived_final, backend GP/BC) + endpoint + tests. Spec: S1,S2,S3,S4,S5,S6,S10. Route: inline. Status: done (RED: ImportError modulo; GREEN: export_rows 7, export 20, export_resource 5). Commit 7e7fde8.
- T3. Front (boton + consulta admin) + quitar `?supplier=` de documenteme + verificacion. Spec: S5,S9,S11. Route: inline. Status: done (boton/modal; index.py ignora supplier; JS_OK; tests verdes; sin cambios doctype). Commit 45f20d0.
- T4. Correccion semantica de "Procesada en qlip" (arrived_final=1 -> "No", 0 -> "Sí") + modal propio con botones Sí/No y cierre sin accion + mensaje sin "(Procesada en qlip)". Spec: S4,S5,S6. Route: inline. Status: done (tests export_rows/export/export_resource 32 passed; JS_OK). Commit b3ae4a7.

## Log

- L1 (solicitud original, verbatim): "el usuario quiere poder descargar un excel de las facturas que tiene en su vista
debemos crear un excel con los mismos campos que se tienen en la vista con el mismo titulo, anadiremos una adicionas de "Procesada en qlip" que indicara si o no si el campo arrived_final esta marcado
este excel tiene varias cosas q tomar en cuenta para generarse
1.-  solo debe exportarse las facturas que tiene permitido el usuario para ver
2.- se debe hacer en base a los filtros
realiza el analisis de la implementacion"

- L2 (decisiones del usuario, verbatim): "Exportar solo facturas visibles (qp_SP_DocumentDetail) y leer arrived_final de su sync line ligada: aqui tenemos una disyuntiva, realmente no es necesario el campo arrived_final, pero el usuario se a quejado de q no ve ciertas facturas y resulta q es porque llegaron arrival_final = 1, entonces yo suguiero q al exportar, si es un administrador o administrador documenteme se le consulte si quiere incluir las lineas con arrival_final

Bug actual de fechas: antes de continuar validemos este bug en detalle
Hay que decidir si el export lo incluye siempre (recomendado para respetar el contexto /monitor/documenteme?supplier=...). no existe el contexto monitor/documenteme?supplier=... no se deberia permitir

Conviene sanear del lado servidor: de acuerdo... eso aplica la la lista y el export"

- L3 (validacion bug fechas): `public/js/qp_supplier_front.js:428-446` exige `$start_date.val() && $end_date.val()`; con una sola fecha no agrega el filtro (antes `f05b4f2` soportaba solo inicio). `nvfac_fech` es Datetime: Frappe `between` suma 1 dia al limite superior; usar `between [end, end]` para solo fin y `>=` para solo inicio.
- L4 (inicio implementacion): rama `feat/documenteme-export-excel` creada desde `develop-documenteme`.
- L5 (implementacion, evidencia): commits 9372970 (saneamiento filtros + fix fechas), 7e7fde8 (export Excel backend), 45f20d0 (front + quitar supplier context). Tests nuevos: `test_documenteme_filter_sanitize.py` 8, `test_documenteme_export_rows.py` 7, `test_documenteme_pagination_filters.py` 3, `test_documenteme_export.py` 20, `test_documenteme_export_resource.py` 5 (43 passed combinados). Regresion relacionada: `test_documenteme_access.py` 32, `test_pagination_super_approve.py` 3, `test_enrich_document_detail.py` 38, `test_enrich_document_list.py` 22, `test_sim_view_in_memory.py` 3, `test_simulation_store.py` 35, `test_documenteme_detail_templates.py` 12, `test_documenteme_runtime.py` 10. `test_data_facade.py::TestRealFacade::test_get_v_doc_names_real_devuelve_strings` falla igual que en `develop-documenteme` (baseline, entorno sin contexto frappe).
- L5 (verificacion JS): `node --check` OK en `qp_supplier_front.js` e `index.js`; harness Node de `getValidInputs` verifico ambas fechas, solo inicio (`>=`), solo fin (`between [end,end]`), rango invertido (omite) y vacias (omite).
- L5 (operativo): no requiere `bench migrate` (sin campos/doctypes nuevos). El cambio en `public/js/qp_supplier_front.js` requiere `bench build --app qp_supplier_front` para publicar assets.
- L5 (nota de entorno): el arbol compartido tenia cambios concurrentes ajenos (batch observations) que no se incluyeron en los commits de esta rama.
- L6 (RDD): `gentle-ai review mode status` = on (default). `gentle-ai review assess --base-ref develop-documenteme --committed-only` (con `--untracked-scope=exclude` para los no trackeados ajenos) = risk medium (`executable_change`: `public/js/qp_supplier_front.js`), `review_due=false`, reason `under_budget`; no se inicia review.
- L6 (riesgo): cambio aditivo de lectura; el endpoint reutiliza `get_assigned_sync_lines_filters` sin modificar auth/permisos; el filtro de acceso se prueba para Sede/Compras y admin. Sin `bench migrate`; requiere `bench build --app qp_supplier_front` por el JS publico.
- L7 (correccion del usuario, verbatim): "en el mensaje de aprobacion elimina el (Procesada en qlip), estas tomandolas al reves si es 1 se proceso externamente si es 0 se proceso en qlip
en el mensaje dice q respondas si o no
pero los botones dicen close y si... el boton close hace las veces del boton no pero confunde, deberias agregar el boton no y q close cierre el modal"
- L7 (implementacion): commit b3ae4a7. `export_rows`: "Procesada en qlip" = "No" si `arrived_final=1`, "Sí" si 0/vacio. Modal `templates/modal/export_excel_confirm.html` con botones "No"/"Sí"; la X (`data-dismiss`) solo cierra sin exportar. Mensaje sin "(Procesada en qlip)". Tests export_rows/export/export_resource: 32 passed; `node --check` OK.
