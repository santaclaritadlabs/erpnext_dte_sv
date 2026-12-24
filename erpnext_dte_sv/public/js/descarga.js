// Los cuadros para pedir los archivos de un período y para probar la copia externa, y las direcciones de lo que se baja.
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.descarga = (() => {
	const METODO = "erpnext_dte_sv.descarga.";
	const emisores = () => frappe.boot.dte_emisores || {};
	const abrir = (nombre) => frappe.set_route("Form", "Descarga DTE", nombre);
	const bajar = (metodo, valores) => window.open(`/api/method/${METODO}${metodo}?${$.param(valores)}`);

	// campos: los que eligen mes. Solo ofrecen los meses que tienen documentos. mas: otros campos.
	function cuadro({ titulo, accion, empresa, campos, mas = [], con_ambiente, metodo }) {
		const leer = () => {
			const pedido = { empresa: dialogo.get_value("empresa") || empresa };
			if (con_ambiente) pedido.ambiente = dialogo.get_value("ambiente") || emisores()[pedido.empresa];
			return frappe.xcall(`${METODO}meses`, pedido).then((meses) => {
				campos.forEach(({ fieldname }) => {
					dialogo.set_df_property(fieldname, "options", meses);
					// Lo habitual es cerrar el mes pasado.
					const pasado = frappe.datetime.add_months(frappe.datetime.month_start(), -1);
					dialogo.set_value(fieldname, (meses.find((m) => m.value <= pasado) || meses[0])?.value);
				});
				dialogo.set_df_property("sin_dte", "hidden", meses.length ? 1 : 0);
				dialogo.get_primary_btn().toggle(Boolean(meses.length));
			});
		};
		const dialogo = new frappe.ui.Dialog({
			title: titulo,
			fields: [
				{ fieldname: "empresa", label: "Empresa", fieldtype: "Select", options: Object.keys(emisores()), default: empresa,
					hidden: Object.keys(emisores()).length < 2, change: () => dialogo.set_value("ambiente", emisores()[dialogo.get_value("empresa")]).then(leer) },
				{ fieldname: "ambiente", label: "Ambiente", fieldtype: "Select", options: ["Producción", "Pruebas"], default: emisores()[empresa],
					depends_on: `eval:${Boolean(con_ambiente)} && (frappe.boot.dte_en_dos_ambientes || []).includes(doc.empresa)`, change: leer },
				...campos.map((campo) => ({ ...campo, fieldtype: "Select", reqd: 1 })),
				...mas,
				{ fieldname: "sin_dte", fieldtype: "HTML", hidden: 1, options: `<p class="text-muted">Todavía no hay documentos</p>` },
			],
			primary_action_label: accion,
			primary_action: ({ sin_dte, ...valores }) => {
				if (!con_ambiente) delete valores.ambiente;
				return frappe.xcall(METODO + metodo, valores).then((nombre) => {
					dialogo.hide();
					abrir(nombre);
				});
			},
		});
		dialogo.show();
		leer();
		return dialogo;
	}

	const recordada = () => {
		const empresa = localStorage.getItem("dte_empresa");
		return empresa in emisores() ? empresa : Object.keys(emisores())[0];
	};

	return {
		abrir,
		pedir: () => {
			const dialogo = cuadro({
				titulo: "Descargar un período", accion: "Preparar", empresa: recordada(), con_ambiente: true, metodo: "pedir",
				campos: [
					{ fieldname: "desde", label: "Desde", change: () => {
						const { desde, hasta } = dialogo.get_values(true);
						if (!hasta || hasta < desde) dialogo.set_value("hasta", desde);
					} },
					{ fieldname: "hasta", label: "Hasta" },
				],
				mas: [{ fieldname: "incluye", label: "Emitidos o recibidos", fieldtype: "Select", reqd: 1,
					options: ["Emitidos y recibidos", "Emitidos", "Recibidos"], default: "Emitidos y recibidos" }],
			});
		},
		probar: (empresa) => cuadro({ titulo: "Probar respaldo", accion: "Probar", empresa, metodo: "probar_respaldo", campos: [{ fieldname: "mes", label: "Mes" }] }),
		repetir: (nombre) => frappe.xcall(`${METODO}repetir`, { nombre }).then(abrir),
		bajar_zip: (nombre, archivo) => bajar("bajar_zip", { nombre, archivo }),
		bajar_indice: (nombre) => bajar("bajar_indice", { nombre }),
	};
})();
