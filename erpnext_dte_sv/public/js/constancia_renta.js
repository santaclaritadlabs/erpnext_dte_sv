// La constancia de retención de renta en su registro, en la compra y en el pago. Las acciones que aplican las decide el servidor.
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.botones_de_la_constancia = function (frm, c, grupo) {
	const llamar = (metodo, args, mensaje) =>
		frappe.xcall(`erpnext_dte_sv.constancia_renta.${metodo}`, { nombre: c.nombre, ...args }).then(() => {
			frappe.show_alert({ message: mensaje, indicator: "green" });
			frm.reload_doc();
		});
	const botones = {
		imprimir: [__("Imprimir constancia"), () => {
			const w = window.open(`/api/method/erpnext_dte_sv.constancia_renta.imprimir?nombre=${encodeURIComponent(c.nombre)}`);
			if (!w) frappe.msgprint(__("Permita las ventanas emergentes para imprimir la constancia."));
		}],
		reenviar: [__("Reenviar por correo"), () =>
			frappe.prompt({ fieldname: "correo", fieldtype: "Data", options: "Email", label: __("Correo"), default: c.correo || "", reqd: 1 },
				(v) => llamar("reenviar", { correo: v.correo }, __("Constancia en la cola de correo")), __("Reenviar por correo"), __("Enviar"))],
		adjuntar_firmada: [__("Adjuntar firmada"), () =>
			new frappe.ui.FileUploader({
				folder: "Home",
				allow_multiple: false,
				allow_toggle_private: false,
				make_attachments_public: false,
				restrictions: { allowed_file_types: [".pdf", ".jpg", ".jpeg", ".png"] },
				on_success: (archivo) => llamar("adjuntar_firmada", { archivo: archivo.file_url }, __("Constancia firmada guardada")),
			})],
	};
	c.acciones.forEach((a) => frm.add_custom_button(...botones[a], grupo));
};

erpnext_dte_sv.constancia_del_documento = async function (frm) {
	if (frm.doc.docstatus === 0 || !frm.doc.tax_withholding_group) return;
	const documento = frm.docname;
	const c = await frappe.xcall("erpnext_dte_sv.constancia_renta.del_documento", { doctype: frm.doctype, name: documento });
	if (!c || frm.docname !== documento) return;
	const colores = { "Enviada": "green", "Impresa": "green", "Anulada": "gray", "Error al enviar": "red" };
	frm.set_intro(__("Constancia {0}: {1}", [c.nombre, c.estado.toLowerCase()]), colores[c.estado] || "orange");
	erpnext_dte_sv.botones_de_la_constancia(frm, c, __("Constancia de renta"));
};

// El archivo se carga con tres formularios: los eventos se registran una sola vez.
if (!erpnext_dte_sv.constancia_registrada) {
	erpnext_dte_sv.constancia_registrada = true;
	frappe.ui.form.on("Purchase Invoice", { refresh: (frm) => erpnext_dte_sv.constancia_del_documento(frm) });
	frappe.ui.form.on("Constancia de retencion de renta", {
		async refresh(frm) {
			frm.disable_save();
			erpnext_dte_sv.botones_de_la_constancia(frm, await frappe.xcall(
				"erpnext_dte_sv.constancia_renta.de_la_constancia", { nombre: frm.docname }));
		},
	});
}
