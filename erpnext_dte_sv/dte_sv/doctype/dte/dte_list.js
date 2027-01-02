{% include "erpnext_dte_sv/public/js/vista_reporte.js" %}
{% include "erpnext_dte_sv/public/js/subir_dte.js" %}

// «DTE y eventos»: el registro DTE en la vista «Reporte» de Frappe, con sus columnas iniciales y sus enlaces.
(() => {
	const ANCHOS = { fecha_emision: 115, numero_control: 325, tipo_dte: 105, receptor: 125, total_pagar: 110, estado: 125, descargables: 100 };
	const abre = (texto, nombre) => erpnext_dte_sv.enlace_al_registro("DTE", texto, nombre);
	const VISTA = {
		doctype: "DTE",
		titulo: "DTE y eventos",
		columnas: {
			computadora: ["fecha_emision", "numero_control", "tipo_dte", "receptor", "total_pagar", "estado", "descargables"],
			celular: ["receptor", "total_pagar", "estado", "numero_control"],
		},
		anchos: { computadora: ANCHOS, celular: { ...ANCHOS, receptor: 100, total_pagar: 95 } },
		// El nombre del registro es el código de generación, que ya es un campo que se puede agregar.
		ocultos: ["name", "docstatus"],
		botones: ["Print", "Export"],
		celdas: {
			numero_control: (valor, nombre) => abre(valor || "Sin número", nombre),
			receptor: (valor, nombre) => abre(valor || "", nombre),
			estado: erpnext_dte_sv.celda_de_estado("DTE"),
			descargables: erpnext_dte_sv.celda_de_archivos((nombre) => nombre),
		},
	};
	const en_uso = erpnext_dte_sv.empresa_en_uso();

	frappe.listview_settings["DTE"] = {
		filters: [
			["fecha_emision", "Timespan", "this month"],
			...(en_uso ? [["empresa", "=", en_uso.empresa], ["ambiente", "=", en_uso.ambiente]] : []),
		],
		get_indicator: (doc) => [doc.estado, erpnext_dte_sv.color_del_estado("DTE", doc.estado), `estado,=,${doc.estado}`],
		// El servidor manda dte_emisores solo a quien administra los DTE.
		refresh: (lista) => frappe.boot.dte_emisores && lista.page.set_primary_action(__("Subir DTE"), () => erpnext_dte_sv.subir_dte(() => lista.refresh())),
		onload: (lista) => lista.view_name === "Report" && !lista.report_name && erpnext_dte_sv.vista_reporte(lista, VISTA),
	};
})();
