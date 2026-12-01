# Feature: Banco por producto (modo conmutable)

Branch: `develop-notested`. Delivery: work-unit commits on this branch. Tests: `/workspace/development/mentum_localhost/env/bin/pytest <file>`.

## Specs

S1. Config en MasterSetup para elegir modo de banco.
> "incluye una configuracion en master setup para decidir si es por banco de producto o banco de recepciones"

S2. El flag es genérico; GP hoy, BC futuro si usa homologación.
> "el banco de producto es solo para gp por ahora"
> "si un cliente se sincroniza con bc y si usa la homologacion q pudiera simplemente conectar al banco por producto"

S3. Auto-aprobación por producto (cantidad + precio), multi-recibo, todo-o-nada.
> "si el precio de de la factura difiere al de la recepcion no se debe aprobar automaticamente"
> "si la cantidad de la factura es mayor a la de la recepcion no se aprueba automaticamente"
> "una orden puede tener mas de una recepcion, la factura puede tomar de ambas si en la recepcion 1 item 4 tiene 25 libre y la recepcion 2 tiene 40 libres y la factura requiere 65 producto puede tomarlos, lo q no puede es reservar productos si no completa la orden es decir en mimo ejemplo pero la factura requiere 100, pss en ese caso no puede bloquar las 65 disponibles"
> Sobrante libre para otra factura: factura A50/B50 sobre recibo A100/B100/C100 deja A50/B50/C100 disponibles.

S4. Sin homologación en modo producto: bloqueo + alerta (sin fallback a monto).
> "si esta activo la homologacion se bloquearia con alerta"

S5. Selección manual por producto y cantidad.
> "por monto el usuario puede decidir manualmente cual recepcion asignar a la factura, en este caso debe poder elegir q producto asignar a la factura"

S6. BC y collection conservan el banco por monto.

S7. Consumo por línea de recepción y payload con cantidad de la factura y referencias de recibo (split si toma de varios).

## Tasks

- T1 — Config `documenteme_bank_mode` + `bank_mode()` real/memoria + helper puro. Route: inline. Status: done (tests: 10 passed). Commit: 176aa70.
- T2 — Doctype `qp_SP_ReceiptLineConsumption` + adapter de disponibilidad/reserva/consumo. Route: inline. Status: done (tests: 18 passed). Commit: ebdbcda.
- T3 — Núcleo puro `uses_cases/documenteme/product_bank.py` + tests. Route: inline. Status: done (tests: 14 passed). Commit: 2494fb5.
- T4 — Puerto `allocation_port` + cableado en `approve_documents_core`. Route: inline. Status: done (product allocation wired for auto path; manual via T7). Commit: 2494fb5.
- T5 — Líneas de payload por producto (split multi-recibo). Route: inline. Status: done. Commit: 2494fb5.
- T6 — Promoción E→V / auto-aprobación / auto-asignación. Route: inline. Status: done. Commit: 0b1bda1.
- T7 — Selección manual (backend `get_bank`/`apply`). Route: inline. Status: done. Commit: 31c6679.
- T8 — Front (row.html + index.js + enrich). Route: inline. Status: done (`bench build` pendiente en el sitio). Commit: bce6987.
- T9 — Superaprobación por líneas asignadas. Route: inline. Status: done. Commit: eab6dd9.
- T10 — Simulación/memoria + seeds. Route: inline. Status: pending. Product mode is disabled in simulation (falls back to receipt bank) via `_product_bank_selected`.
- T11 — Suite, docs y rollout. Route: inline. Status: pending (docs update requires user confirmation per AGENTS).
- T12 — Vista definitiva fiel al consumo por línea (recibos compartidos / producto en varios recibos): banco definitivo desde `qp_SP_ReceiptLineConsumption`, monto por factura, `claimed_by_me_qty` en el input y read-only; se omite la promoción a `V` por monto en modo producto. Route: inline. Status: done (tests: 41 + 3 passed). Caso real: `SETT0501461`.

## Known limitations / follow-ups

- Concurrency: auto-approval allocates in memory, sends, then consumes (same pattern as the receipt bank). A pre-send reservation with release-on-failure is a hardening follow-up.
- Simulation (T10) still uses the receipt bank; product mode is explicitly gated off when `data is not None`.
- `bench migrate` is required for `documenteme_bank_mode` and `qp_SP_ReceiptLineConsumption`; `bench build` for the front.

## Log

L1 (original): "tenemos una modificacion q analizar, el cliente de gp solicita que podamos seleccionar los productos de la recepcionq se asignan a las facturas es decir si la factura tiene 2 productos y la recepcion tiene 10, q solo se asignen los dos q tiene la factura y sean esos los q se envien, gp si maneja la homologacion de productos por lo q lo hace viable, pero se q seria un cambio importante porq ya no se usaria el banco de recepciones sino q se tendria q hacer macth por producto, si bien es una mejora ya q la informacion enviada es mas fiel al flujo, tenemos q evaluar el impacto"

L2 (scope): "primero definamos el alcance porque hay cosas q validar. 1.- actualmente se aprueba automaticamente por monto total de la factura y recepcion ... si el precio de de la factura difiere al de la recepcion no se debe aprobar automaticamente ... si la cantidad de la factura es mayor a la de la recepcion no se aprueba automaticamente ... no puede reservar productos si no completa la orden".

L3 (decisiones): banco de producto solo GP por ahora; flag en MasterSetup; selección manual por producto.

L4 (BC futuro): "si un cliente se sincroniza con bc y si usa la homologacion q pudiera simplemente conectar al banco por producto". Gate por homologación, no por backend.

L5 (block): "si esta activo la homologacion se bloquearia con alerta".

L6 (arranque): "antes de arrancar actualiza develop-notested con los cambios de develop-documenteme y realiza la tarea en la rama develop-notested".

L7 (fix vista definitiva, alpla.qa): "la factura SETT0501461 fue aprobada esta tenia orden y recibo, pero al pasar a creada en gp no le aparece los recibos" + "q pasa si solo tomaste 1 producto en varios recibos". Causa: la vista definitiva leia `Purchase Receipt.qp_invoice`; el banco por producto vincula por `qp_SP_ReceiptLineConsumption.invoice_doc`. Corregido T12. Evidencia en QA: `EA2026-003618` compartido por SETT0501460/1461 (100 c/u) ahora muestra 100 por factura (agregado 200), monto 1.776.900 (no 6.692.250) y read-only.
