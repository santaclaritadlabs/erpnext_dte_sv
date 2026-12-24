{% include "erpnext_dte_sv/public/js/vista_reporte.js" %}
{% include "erpnext_dte_sv/public/js/recibidos.js" %}

// «Documentos recibidos»: lo que entregaron los proveedores, en la vista «Reporte» de Frappe.
(() => {
	const DT = "Documento Recibido";
	const ANCHOS = { fecha_emision: 115, numero: 325, tipo: 105, emisor_nombre: 125, total: 100, estado: 115, descargables: 95 };
	const abre = (texto, nombre) => erpnext_dte_sv.enlace_al_registro(DT, texto, nombre);
	const VISTA = {
		doctype: DT,
		titulo: "Documentos recibidos",
		columnas: {
			computadora: ["fecha_emision", "numero", "tipo", "emisor_nombre", "total", "estado", "descargables"],
			celular: ["emisor_nombre", "total", "estado", "numero"],
		},
		anchos: { computadora: ANCHOS, celular: { ...ANCHOS, emisor_nombre: 120, total: 95 } },
		ocultos: ["name", "docstatus"],
		botones: ["Export"],
		celdas: {
			numero: (valor, nombre) => abre(valor || "Sin número", nombre),
			emisor_nombre: (valor, nombre) => abre(valor || "", nombre),
			estado: erpnext_dte_sv.celda_de_estado(DT),
			descargables: erpnext_dte_sv.celda_de_archivos((nombre, fila) => fila?.codigo || nombre),
		},
	};
	const en_uso = erpnext_dte_sv.empresa_en_uso();
	// Una factura del exterior y un documento en papel no tienen ambiente: aparecen con cualquiera de los dos.
	const el_otro = { "Pruebas": "Producción", "Producción": "Pruebas" };

	function compras_sin_documento() {
		frappe.route_options = {
			dte_documento_recibido: ["is", "not set"], docstatus: ["!=", 2], dte_tipo_dte: ["!=", "14"],
			...(en_uso ? { company: en_uso.empresa } : {}),
		};
		frappe.set_route("List", "Purchase Invoice", "List");
	}

	frappe.listview_settings[DT] = {
		add_fields: ["codigo"],
		filters: [
			["fecha_emision", "Timespan", "this month"],
			...(en_uso ? [["empresa", "=", en_uso.empresa], ["ambiente", "!=", el_otro[en_uso.ambiente]]] : []),
		],
		get_indicator: (d) => [d.estado, erpnext_dte_sv.color_del_estado(DT, d.estado), `estado,=,${d.estado}`],
		onload(lista) {
			if (lista.view_name !== "Report" || lista.report_name) return;
			erpnext_dte_sv.vista_reporte(lista, VISTA);
			if (frappe.model.can_read("Purchase Invoice")) lista.page.add_button("Compras sin documento", compras_sin_documento);
		},
		refresh: (lista) => lista.page.set_primary_action("Subir", () => erpnext_dte_sv.recibidos.subir_varios(() => lista.refresh())),
	};
})();
