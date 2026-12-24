// «Columnas»: cada persona elige cuáles ve en una tabla y en qué orden. Se guardan en sus preferencias de Frappe.
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.columnas = (() => {
	const e = frappe.utils.escape_html;
	const leer = (tabla) => frappe.model.user_settings.get(tabla).then((s) => s.columnas || []);

	const renglon = (columna, elegida) =>
		$(`<li class="d-flex align-items-center py-1" data-columna="${e(columna.fieldname)}" style="gap: var(--margin-sm)">
			<span class="sortable-handle" style="cursor: grab">${frappe.utils.icon("grip", "xs")}</span>
			<label class="flex-grow-1 mb-0"><input type="checkbox" ${elegida ? "checked" : ""}> ${e(columna.label)}</label>
			<button type="button" class="btn btn-default btn-xs" data-mover="-1" aria-label="Subir ${e(columna.label)}">${frappe.utils.icon("chevron-up", "xs")}</button>
			<button type="button" class="btn btn-default btn-xs" data-mover="1" aria-label="Bajar ${e(columna.label)}">${frappe.utils.icon("chevron-down", "xs")}</button>
		</li>`);

	// columnas: las que se ven y después las demás, con «hidden». al_guardar recibe los nombres elegidos; vacío es «Restablecer».
	function elegir(tabla, columnas, al_guardar) {
		const $lista = $(`<ul class="list-unstyled mb-0"></ul>`).append(columnas.map((c) => renglon(c, !c.hidden)));
		const marcadas = () => $lista.find("input:checked");
		// La última no se puede quitar.
		const revisar = () => marcadas().prop("disabled", marcadas().length === 1);
		const guardar = (elegidas) =>
			frappe.model.user_settings.save(tabla, "columnas", elegidas).then(() => {
				cuadro.hide();
				al_guardar(elegidas);
			});
		$lista.on("change", "input", revisar);
		$lista.on("click", "[data-mover]", (ev) => {
			const $renglon = $(ev.currentTarget).closest("li");
			if (ev.currentTarget.dataset.mover === "1") $renglon.next().after($renglon);
			else $renglon.prev().before($renglon);
			ev.currentTarget.focus();
		});
		const cuadro = new frappe.ui.Dialog({
			title: "Columnas",
			fields: [{ fieldtype: "HTML", fieldname: "lista" }],
			primary_action_label: "Listo",
			primary_action: () => guardar(marcadas().closest("li").toArray().map((li) => li.dataset.columna)),
			secondary_action_label: "Restablecer",
			secondary_action: () => guardar([]),
		});
		cuadro.fields_dict.lista.$wrapper.append($lista);
		new Sortable($lista[0], { handle: ".sortable-handle", animation: 150 });
		revisar();
		cuadro.show();
	}

	return { leer, elegir };
})();
