const CON_COPIAR = ["numero_control", "codigo_generacion", "sello"];

// Registro DTE: solo lectura. Cada botón hace una sola cosa y aparece solo cuando aplica (RNF-098).
frappe.ui.form.on("DTE", {
	refresh(frm) {
		frm.disable_save();
		const d = frm.doc;
		if (d.documento) frm.add_custom_button(`Ver ${__(d.documento_tipo).toLowerCase()}`, () => frappe.set_route("Form", d.documento_tipo, d.documento));
		const onload = d.__onload || {};
		if (onload.dte_reemplazo) frm.add_custom_button("Ver DTE de reemplazo", () => frappe.set_route("Form", "DTE", onload.dte_reemplazo));
		frm.add_custom_button("Ver bitácora", () => frappe.set_route("List", "Bitacora DTE", "List", { dte: d.name }));
		frm.$wrapper.find(".dte-copiar").remove();
		CON_COPIAR.filter((campo) => d[campo]).forEach((campo) =>
			$(`<button type="button" class="btn btn-xs btn-default ml-2 dte-copiar" aria-label="Copiar" title="Copiar">${
				frappe.utils.icon("copy", "sm")}</button>`)
				.on("click", () => frappe.utils.copy_to_clipboard(d[campo]))
				.appendTo(frm.fields_dict[campo].$wrapper.find(".control-value")));
		(d.archivos || []).forEach((a) =>
			frm.add_custom_button(a.nombre, () => window.open(`/api/method/erpnext_dte_sv.conservacion.descargar?nombre=` +
				`${encodeURIComponent(d.name)}&archivo=${encodeURIComponent(a.nombre)}`), "Descargar"));
		if (d.estado === "Contingencia" && d.etapa_contingencia) frm.dashboard.set_headline(
			`Contingencia: ${frappe.utils.escape_html(d.etapa_contingencia)}`);
		if (["Documento", "Evento de Retorno"].includes(d.clase) && d.documento) {
			erpnext_dte_sv.seccion_invalidacion(frm, { doctype: d.documento_tipo, name: d.documento, dte: d.name });
		}
		frappe.xcall("erpnext_dte_sv.entrega.acciones_del_dte", { nombre: d.name }).then((acciones) => {
			erpnext_dte_sv.botones_del_dte(frm, { nombre: d.name, acciones, correo: d.correo_receptor });
			if (!acciones.includes("regenerar")) return;
			frappe.xcall("erpnext_dte_sv.entrega.ajustes_cambiaron", { nombre: d.name }).then((cambiaron) => {
				if (!cambiaron) return;
				frm.add_custom_button("Imprimir copia con los ajustes actuales", () =>
					window.open(`/api/method/erpnext_dte_sv.entrega.copia_con_ajustes_actuales?nombre=${encodeURIComponent(d.name)}`),
				"Representación gráfica");
			});
		});
	},
});
