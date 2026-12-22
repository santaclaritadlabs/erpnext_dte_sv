# erpnext_dte_sv

App de Frappe que conecta ERPNext con el Sistema de Transmisión de Documentos Tributarios Electrónicos (DTE) del Ministerio de Hacienda de El Salvador.

Desarrollado por [Santa Clarita Digital Labs](https://santaclaritadlabs.com).

La documentación técnica se lee en [santaclaritadlabs.github.io/erpnext_dte_sv](https://santaclaritadlabs.github.io/erpnext_dte_sv/).

## Estado

**Todavía no está listo para Producción.** Ya están construidas estas partes:

- [App y configuración del emisor](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/app-y-configuracion.html): catálogos del MH, emisor por empresa, establecimientos, puntos de venta y correlativo del número de control.
- [Firma y autenticación](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/firma-y-autenticacion.html) ante el MH.
- [Factura Electrónica (01)](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/factura-punta-a-punta.html): emisión desde la factura de venta y el punto de venta, representación gráfica, entrega por correo y conservación.
- [Reintentos y contingencia](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/reintentos-y-contingencia.html) cuando el MH no responde.
- [Invalidación](https://santaclaritadlabs.github.io/erpnext_dte_sv/specs/invalidacion.html) de la Factura Electrónica.

Los demás tipos de DTE todavía no se emiten. El avance por requisito está en la [matriz de trazabilidad](https://santaclaritadlabs.github.io/erpnext_dte_sv/trazabilidad.html#avance).

Versiones soportadas: ERPNext y Frappe v16.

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
