# erpnext_dte_sv

App de Frappe que conecta ERPNext con el Sistema de Transmisión de Documentos Tributarios Electrónicos (DTE) del Ministerio de Hacienda de El Salvador.

La documentación técnica está en [`docs/`](docs/index.html) y se publica con GitHub Pages.

## Estado

Está construida la parte de [app y configuración del emisor](docs/specs/app-y-configuracion.html): catálogos del MH, emisor por empresa, establecimientos, puntos de venta, correlativo del número de control y campos agregados a ERPNext. Todavía no firma ni transmite. El avance por requisito está en la [matriz de trazabilidad](docs/trazabilidad.html#avance).

Versiones soportadas: ERPNext y Frappe v16.

## Instalación

```bash
cd frappe-bench
bench get-app https://github.com/santaclaritadlabs/erpnext_dte_sv --branch main
bench --site <sitio> install-app erpnext_dte_sv
```

La configuración paso a paso está en [Instalación y conexión](docs/05-configuracion-erpnext/instalacion.html).

## Pruebas

Las reglas del MH viven en `erpnext_dte_sv/reglas/` y no usan la base de datos. Se prueban con pytest y se mide la calidad de esas pruebas con mutmut, desde la carpeta de la app y con el Python del bench:

```bash
cd frappe-bench/apps/erpnext_dte_sv
../../env/bin/python -m pytest
PATH=$PWD/../../env/bin:$PATH mutmut run
```

Las pruebas de integración, incluidas las de compatibilidad con ERPNext (CMP-01 a CMP-03), corren en un sitio de pruebas con ERPNext y la app instalados:

```bash
bench --site <sitio-de-pruebas> set-config allow_tests true
bench --site <sitio-de-pruebas> run-tests --app erpnext_dte_sv
```

## Licencia

Por definir.
