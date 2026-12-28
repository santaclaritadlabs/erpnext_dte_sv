// Pantalla de punto de venta: «Imprimir DTE» en el resumen de la venta, aviso al quedar sellado y aviso si el sello
// tarda. El recibo de ERPNext no es el DTE: el papel que se entrega al cliente sin correo es el PDF guardado del DTE.
(() => {
	const ESPERA_SELLO = 15000;
	const imprimir = (dte) => {
		if (!window.open(`/api/method/erpnext_dte_sv.entrega.imprimir?nombre=${encodeURIComponent(dte)}`)) {
			frappe.msgprint(__("Permite las ventanas emergentes para imprimir el DTE."));
		}
	};
	const del_documento = (doctype, name) =>
		frappe.xcall("erpnext_dte_sv.entrega.del_documento", { doctype, name }).then(([r]) => r || null);
	let resumen = null; // el resumen de venta que está a la vista
	const boton = (r, dte) => {
		if (r.$summary_btns.find(".dte-btn").length) return;
		$(`<div class="summary-btn btn btn-default dte-btn">${__("Imprimir DTE")}</div>`)
			.appendTo(r.$summary_btns).on("click", () => imprimir(dte));
	};

	const aviso_sellado = (factura, dte, sin_correo) => {
		const d = new frappe.ui.Dialog({
			title: __("DTE de {0} sellado", [factura]),
			primary_action_label: __("Imprimir DTE"),
			primary_action: () => {
				imprimir(dte);
				d.hide();
			},
		});
		d.$body.html(`<p>${sin_correo ? __("La venta no tiene correo: imprime el DTE y entrégaselo al cliente.") :
			__("El DTE se envió al correo del cliente. Puedes imprimirlo si lo pide.")}</p>`);
		d.show();
	};

	// Venta en contingencia (ESP-008): el DTE firmado sin sello se entrega ya; el sello llega después.
	const LISTO = ["Procesado", "Contingencia"];
	frappe.realtime.on("dte_contingencia", async (r) => {
		if (frappe.get_route()[0] !== "point-of-sale") return;
		const dte = await del_documento(r.doctype, r.factura);
		if (!dte) return;
		if (resumen && resumen.doc && resumen.doc.name === r.factura) boton(resumen, dte.name);
		const d = new frappe.ui.Dialog({ title: __("Venta en contingencia"), primary_action_label: __("Imprimir DTE"),
			primary_action: () => { imprimir(dte.name); d.hide(); } });
		d.$body.html(`<p>${__("El MH no responde: el DTE de {0} se emitió en contingencia, sin sello. Es válido; el " +
			"conector lo informará al MH cuando vuelva.", [r.factura])} ${dte.correo_receptor ?
			__("Se envió al correo del cliente.") : __("La venta no tiene correo: imprímelo y entrégaselo al cliente.")}</p>`);
		d.show();
	});

	frappe.realtime.on("dte_sellado", async (r) => {
		if (frappe.get_route()[0] !== "point-of-sale") return;
		const dte = await del_documento(r.doctype, r.factura);
		if (!dte) return;
		if (resumen && resumen.doc && resumen.doc.name === r.factura) boton(resumen, dte.name);
		aviso_sellado(r.factura, dte.name, !dte.correo_receptor);
	});

	// Una venta de una caja ya cerrada que el MH no aceptó: el cajero de turno llama a su encargado.
	frappe.realtime.on("dte_venta_no_aceptada", (r) => {
		if (frappe.get_route()[0] !== "point-of-sale") return;
		frappe.msgprint({ indicator: "red", title: __("Venta sin corregir"), message: frappe.utils.escape_html(r.texto) });
	});

	const esperar = (doc) => {
		setTimeout(async () => {
			const dte = await del_documento(doc.doctype, doc.name);
			if (!dte || LISTO.includes(dte.estado)) return;
			if (dte.estado === "Rechazado") {
				return frappe.msgprint({ indicator: "red", title: __("DTE rechazado"),
					message: frappe.utils.escape_html(dte.aviso_caja) });
			}
			frappe.msgprint({ indicator: "orange", title: __("DTE sin sello todavía"), message: __(
				"El DTE de {0} todavía no tiene sello. La venta quedó registrada. Atiende al siguiente cliente; cuando " +
				"llegue el sello aparecerá el aviso para imprimir. Si el cliente no puede esperar, imprímelo después desde " +
				"\"{1}\" y entrégaselo cuando vuelva, o envíaselo por correo.", [doc.name, __("Recent Orders")]) });
		}, ESPERA_SELLO);
	};

	const instalar = () => {
		const Resumen = erpnext.PointOfSale && erpnext.PointOfSale.PastOrderSummary;
		if (!Resumen || Resumen.prototype.__dte) return !!Resumen;
		const original = Resumen.prototype.load_summary_of;
		Resumen.prototype.__dte = true;
		Resumen.prototype.load_summary_of = function (doc, after_submission = false) {
			const r = original.call(this, doc, after_submission);
			resumen = this;
			if (doc.docstatus === 1) {
				if (after_submission) esperar(doc);
				del_documento(doc.doctype, doc.name).then((dte) => {
					if (!dte || !LISTO.includes(dte.estado) || this.doc !== doc) return;
					boton(this, dte.name);
				});
			}
			return r;
		};
		return true;
	};
	// Tope de ítems del ticket (DTE-FE-09): al llegar, la caja no agrega otra línea; cambiar cantidades sí se permite.
	const topes = {};
	const tope = (perfil) =>
		(topes[perfil] ??= frappe.xcall("erpnext_dte_sv.eventos.tope_de_items", { pos_profile: perfil }).catch(() => 0));
	// Un ítem de otro dueño en la venta (DTE-TER-01): la caja lo avisa al agregarlo, con el texto del servidor.
	let mandantes = null;
	const avisar_mezcla = async (doc) => {
		mandantes ??= frappe.xcall("erpnext_dte_sv.eventos.con_mandantes").catch(() => false);
		if (!(await mandantes)) return;
		const { nota } = await frappe.xcall("erpnext_dte_sv.eventos.borrador", { doc });
		if (nota) frappe.show_alert({ indicator: "orange", message: frappe.utils.escape_html(nota) }, 15);
	};
	// «Cierre el POS» solo para quien puede crear el cierre: a los demás ERPNext les responde «No permitido».
	const quitar_cierre = (page) => {
		if (frappe.model.can_create("POS Closing Entry")) return;
		page.menu.find(`[data-label="${encodeURIComponent(__("Close the POS"))}"]`).closest("li").remove();
	};
	const instalar_tope = () => {
		const Caja = erpnext.PointOfSale && erpnext.PointOfSale.Controller;
		if (!Caja || Caja.prototype.__dte) return !!Caja;
		const original = Caja.prototype.on_cart_update;
		const menu = Caja.prototype.prepare_menu;
		Caja.prototype.__dte = true;
		Caja.prototype.prepare_menu = function () {
			menu.call(this);
			quitar_cierre(this.page);
		};
		if (window.cur_pos) quitar_cierre(window.cur_pos.page); // el menú pudo armarse antes de instalar esto
		Caja.prototype.on_cart_update = async function (args) {
			const nueva = args && args.item && $.isEmptyObject(this.get_item_from_frm(args.item));
			const maximo = nueva && this.frm.doc.pos_profile ? await tope(this.frm.doc.pos_profile) : 0;
			const lineas = (this.frm.doc.items || []).filter((i) => i.item_code).length;
			if (maximo && lineas >= maximo) {
				frappe.msgprint({ indicator: "orange", title: __("Venta completa"), message: __(
					"Esta venta llegó a {0} ítems. Cobra esta venta y continúa con una nueva.", [maximo]) });
				return;
			}
			const fila = await original.call(this, args);
			if (nueva) avisar_mezcla(this.frm.doc);
			return fila;
		};
		return true;
	};
	// Un cliente que creó un agente y nadie ha revisado no se ofrece; los artículos los filtra el servidor.
	const sin_los_nuevos = (carrito) => {
		const df = carrito?.customer_field?.df;
		if (!df || df.__dte) return;
		const original = df.get_query;
		df.__dte = true;
		df.get_query = () => {
			const consulta = original();
			return { ...consulta, filters: { ...consulta.filters, dte_sin_revisar: 0 } };
		};
	};
	const instalar_clientes = () => {
		const Carrito = erpnext.PointOfSale && erpnext.PointOfSale.ItemCart;
		if (!Carrito || Carrito.prototype.__dte) return !!Carrito;
		const original = Carrito.prototype.make_customer_selector;
		Carrito.prototype.__dte = true;
		Carrito.prototype.make_customer_selector = function () {
			original.call(this);
			sin_los_nuevos(this);
		};
		sin_los_nuevos(window.cur_pos?.cart); // el carrito pudo armarse antes de instalar esto
		return true;
	};
	// «Propina» en la pantalla de pago, antes de los medios de pago. El monto y si se ofrece los dice el formulario de la venta.
	const mostrar_propina = (pago) => {
		const frm = pago.events.get_frm();
		pago.dte_propina?.remove();
		if (!frm.__dte_con_propina) return;
		pago.dte_propina = $(`<div class="dte-propina mb-4"></div>`).insertBefore(pago.$component.find(".payment-section"));
		// ERPNext lleva las teclas de toda la página al medio de pago elegido.
		pago.dte_propina.on("keydown", (e) => e.stopPropagation());
		const control = frappe.ui.form.make_control({
			df: {
				...frm.get_field("dte_propina").df,
				onchange: async function () {
					if (flt(this.value) === flt(frm.doc.dte_propina)) return;
					await frm.set_value("dte_propina", flt(this.value));
					pago.update_totals_section(frm.doc);
				},
			},
			parent: pago.dte_propina,
			render_input: true,
		});
		control.set_value(frm.doc.dte_propina);
	};
	const instalar_propina = () => {
		const Pago = erpnext.PointOfSale && erpnext.PointOfSale.Payment;
		if (!Pago || Pago.prototype.__dte) return !!Pago;
		const original = Pago.prototype.render_payment_section;
		Pago.prototype.__dte = true;
		Pago.prototype.render_payment_section = function () {
			original.call(this);
			mostrar_propina(this);
		};
		return true;
	};
	const listo = () => instalar() & instalar_tope() & instalar_clientes() & instalar_propina();
	if (!listo()) {
		const t = setInterval(() => listo() && clearInterval(t), 300);
	}
})();
