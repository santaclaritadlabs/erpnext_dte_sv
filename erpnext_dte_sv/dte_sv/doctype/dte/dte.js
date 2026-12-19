// Registro DTE: solo lectura. Cada botón hace una sola cosa y aparece solo cuando aplica (RNF-098).
frappe.ui.form.on("DTE", {
	refresh(frm) {
		frm.disable_save();
		const roles = frappe.user_roles;
		const admin = roles.includes("System Manager") || roles.includes("Administrador DTE");
		const d = frm.doc;
		const llamar = (metodo, args, aviso) =>
			frappe.xcall(`erpnext_dte_sv.${metodo}`, { nombre: d.name, ...args }).then(() => {
				if (aviso) frappe.show_alert({ message: aviso, indicator: "green" });
				frm.reload_doc();
			});
		if (d.documento) frm.add_custom_button("Ver factura", () => frappe.set_route("Form", d.documento_tipo, d.documento));
		(d.archivos || []).forEach((a) =>
			frm.add_custom_button(a.nombre, () => window.open(`/api/method/erpnext_dte_sv.conservacion.descargar?nombre=` +
				`${encodeURIComponent(d.name)}&archivo=${encodeURIComponent(a.nombre)}`), "Descargar"));
		if (d.estado === "Contingencia" && d.etapa_contingencia) frm.dashboard.set_headline(
			`Contingencia: ${frappe.utils.escape_html(d.etapa_contingencia)}`);
		if (["Procesado", "Contingencia"].includes(d.estado) && d.clase !== "Evento de Contingencia") {
			frm.add_custom_button("Imprimir DTE", () =>
				window.open(`/api/method/erpnext_dte_sv.entrega.imprimir?nombre=${encodeURIComponent(d.name)}`));
			frm.add_custom_button("Reenviar DTE por correo", () =>
				frappe.prompt({ fieldname: "correo", fieldtype: "Data", options: "Email", label: "Correo", reqd: 1,
					default: d.correo_receptor || "" },
				(v) => llamar("entrega.reenviar", { correo: v.correo }, "DTE en cola para enviar"),
				"Reenviar DTE por correo", "Enviar"));
		}
		if (!admin) return;
		if (d.estado === "Pendiente" && d.motivo_espera !== "DTE-FECHA-02") {
			frm.add_custom_button("Emitir DTE ahora", () => llamar("emision.emitir_ahora", {}, "DTE en cola para emitir"));
		}
		if (d.clase === "Evento de Contingencia" && d.estado === "Rechazado") {
			frm.add_custom_button("Enviar de nuevo el evento", () =>
				frappe.confirm("Se vuelve a armar el evento con los datos corregidos y el mismo código de generación. ¿Enviarlo?",
					() => frappe.xcall("erpnext_dte_sv.contingencia.enviar_evento_de_nuevo", { evento: d.name })
						.then(() => frm.reload_doc())));
		}
		if (["Transmitiendo", "Contingencia"].includes(d.estado) && d.clase !== "Evento de Contingencia") {
			frm.add_custom_button("Consultar DTE en el MH", () => llamar("emision.consultar_en_el_mh", {}));
		}
		if (d.estado === "Procesado") {
			frm.add_custom_button("Regenerar representación gráfica", () =>
				frappe.prompt({ fieldname: "motivo", fieldtype: "Small Text", label: "Motivo", reqd: 1,
					description: "Qué dato mostró mal la representación. Queda en la bitácora; el PDF anterior se conserva." },
				(v) => llamar("entrega.regenerar", { motivo: v.motivo }, "Representación gráfica regenerada"),
				"Regenerar representación gráfica", "Regenerar"), "Representación gráfica");
			frappe.xcall("erpnext_dte_sv.entrega.ajustes_cambiaron", { nombre: d.name }).then((cambiaron) => {
				if (!cambiaron) return;
				frm.add_custom_button("Imprimir copia con los ajustes actuales", () =>
					window.open(`/api/method/erpnext_dte_sv.entrega.copia_con_ajustes_actuales?nombre=${encodeURIComponent(d.name)}`),
				"Representación gráfica");
			});
		}
	},
});
