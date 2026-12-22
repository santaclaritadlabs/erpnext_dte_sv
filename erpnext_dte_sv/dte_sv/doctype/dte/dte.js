// Registro DTE: solo lectura. Cada botón hace una sola cosa y aparece solo cuando aplica (RNF-098).
frappe.ui.form.on("DTE", {
	refresh(frm) {
		frm.disable_save();
		const d = frm.doc;
		if (d.documento) frm.add_custom_button(`Ver ${__(d.documento_tipo).toLowerCase()}`, () => frappe.set_route("Form", d.documento_tipo, d.documento));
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
