# erpnext_dte_sv

App de Frappe que conecta ERPNext con el Sistema de Transmisión de Documentos Tributarios Electrónicos (DTE) del Ministerio de Hacienda de El Salvador.

Desarrollado por [Santa Clarita Digital Labs](https://santaclaritadlabs.com).

La documentación técnica se lee en [santaclaritadlabs.github.io/erpnext_dte_sv](https://santaclaritadlabs.github.io/erpnext_dte_sv/).

## Estado

**Todavía no está listo para Producción.** Ya emite estos documentos y eventos:

- [Factura (01)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/factura-punta-a-punta.html), desde la factura de venta y el punto de venta.
- [Crédito fiscal (03), notas de crédito (05) y de débito (06), y Evento de Retorno (18)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/credito-fiscal-notas-y-retorno.html).
- [Nota de remisión (04)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/nota-de-remision.html).
- [Comprobante de retención (07) y factura de sujeto excluido (14)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/sujeto-excluido-y-retencion.html).
- [Comprobante de liquidación (08)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/terceros-y-liquidaciones.html), para ventas por cuenta de terceros.
- [Factura de exportación (11)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/factura-exportacion.html).
- [Comprobante de donación (15)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/comprobante-donacion.html).
- [Invalidación](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/invalidacion.html) y [contingencia](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/reintentos-y-contingencia.html).

También hace la [retención de renta](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/retencion-renta.html), el [respaldo de los DTE](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/respaldo-de-los-dte.html), la consulta y conciliación en [Administración DTE](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/administracion-dte.html) y el [uso con agentes de IA](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/agentes-de-ia.html) con aprobación de una persona.

El avance por requisito está en la [matriz de trazabilidad](https://santaclaritadlabs.github.io/erpnext_dte_sv/trazabilidad.html#avance).

Versiones soportadas: ERPNext y Frappe v16.

## Límites

Una empresa que haga alguna de estas operaciones no puede documentarla solo con el conector:

- **Liquidar a comercios afiliados como agente de percepción**, por ejemplo un procesador de pagos con tarjeta. No emite el [Documento Contable de Liquidación (09)](https://santaclaritadlabs.github.io/erpnext_dte_sv/limites.html#dcle).
- **Vender con facturas de venta simplificada o comprobantes de control interno** autorizados por el MH. No transmite el [Evento de Operaciones Especiales (17)](https://santaclaritadlabs.github.io/erpnext_dte_sv/limites.html#operaciones-especiales), que las informa cada mes.
- **Cobrar tributos distintos del IVA y del 5 % de turismo por alojamiento**, como FOVIAL o COTRANS. La [factura no se valida](https://santaclaritadlabs.github.io/erpnext_dte_sv/limites.html#otros-tributos).
- **Ajustar o invalidar documentos emitidos con otro sistema.** Se hace [en el sistema que los emitió](https://santaclaritadlabs.github.io/erpnext_dte_sv/limites.html#otro-sistema).

A quién le afecta cada límite, qué pasa en ERPNext y el resto de las operaciones que no se hacen están en [Límites del conector](https://santaclaritadlabs.github.io/erpnext_dte_sv/limites.html).

## Instalación

```bash
cd frappe-bench
bench get-app https://github.com/santaclaritadlabs/erpnext_dte_sv --branch main
bench --site <sitio> install-app erpnext_dte_sv
```

La configuración paso a paso está en [Instalación y conexión](https://santaclaritadlabs.github.io/erpnext_dte_sv/05-configuracion-erpnext/instalacion.html).

## Catálogos del MH

Los catálogos viven como datos en `erpnext_dte_sv/catalogos/`, uno por versión publicada por el MH. Cuando el MH publique otra versión, el archivo nuevo se genera desde su Excel oficial:

```bash
../../env/bin/python scripts/generar_catalogos.py <MH-ST-003.xlsx> erpnext_dte_sv/catalogos/mh-st-003-v1.1.json erpnext_dte_sv/catalogos/mh-st-003-v<versión>.json <versión>
```

La jerarquía de municipios y distritos se toma del archivo anterior. Si el MH agrega un municipio o un distrito, el script se detiene y lo nombra.

## Pruebas

Las reglas del MH viven en `erpnext_dte_sv/reglas/` y no usan la base de datos. Se prueban con pytest y se mide la calidad de esas pruebas con mutmut, desde la carpeta de la app y con el Python del bench:

```bash
cd frappe-bench/apps/erpnext_dte_sv
../../env/bin/python -m pytest
PATH=$PWD/../../env/bin:$PATH mutmut run
```

La carpeta `tests_propiedades/` prueba las reglas con datos que genera Hypothesis: ventas, devoluciones y respuestas del MH al azar. `python -m pytest` corre 300 ejemplos de cada propiedad; para buscar con 5,000: `../../env/bin/python -m pytest tests_propiedades --hypothesis-profile=largo`.

Las pruebas de integración, incluidas las de compatibilidad con ERPNext (CMP-01 a CMP-03), corren en un sitio de pruebas con ERPNext y la app instalados:

```bash
bench --site <sitio-de-pruebas> set-config allow_tests true
bench --site <sitio-de-pruebas> run-tests --app erpnext_dte_sv
```

## Autoría

Este conector lo desarrolla [Santa Clarita Digital Labs](https://santaclaritadlabs.com), un estudio digital de Santa Tecla, El Salvador.

Ayudamos a pequeños negocios a que sus clientes los encuentren, entiendan lo que ofrecen y puedan contactarlos. Escuchamos antes de proponer, y proponemos solo lo que cada negocio pueda mantener. También implementamos ERPNext con facturación electrónica.

¿Tienes un negocio y quieres que te encuentren? La primera conversación es sin costo: [cuéntanos tu caso](https://santaclaritadlabs.com/contacto).

Para consultas sobre este proyecto de código abierto, escribe a [opensource@santaclaritadlabs.com](mailto:opensource@santaclaritadlabs.com).

## Licencia

GNU General Public License, versión 3 (GPL-3.0). El texto completo está en [LICENSE](LICENSE).
