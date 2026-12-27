"""La fila «Administración DTE» en los menús de ERPNext."""

from erpnext_dte_sv.reglas import panel


def test_la_fila_va_despues_de_su_opcion():
	menu = [{"link_to": "Account"}, {"link_to": "Purchase Invoice"}, {"link_to": "Payment Entry"}]
	assert panel.con_entrada("Accounts", menu) == [*menu[:2], panel.ENTRADA, menu[2]]
	assert len(menu) == 3


def test_sin_su_opcion_va_al_final():
	menu = [{"label": "Reports"}, {"link_to": "Customer"}]
	assert panel.con_entrada("Selling", menu) == [*menu, panel.ENTRADA]


def test_cada_menu_recibe_su_propia_fila():
	panel.con_entrada("Buying", [])[0]["label"] = "Otra"
	assert panel.ENTRADA["label"] == panel.BARRA == "Administración DTE"


def test_un_grupo_sin_opciones_no_deja_su_titulo():
	titulo, lista = {"type": panel.TITULO}, {"type": "Link"}
	hoy, codigos, sistema = ({**titulo, "label": t} for t in ("Hoy", "Códigos del MH", "Sistema"))
	assert panel.sin_titulos_vacios([hoy, lista, codigos, sistema, lista]) == [hoy, lista, sistema, lista]
	assert panel.sin_titulos_vacios([hoy, lista, lista, sistema]) == [hoy, lista, lista]
	assert panel.sin_titulos_vacios([]) == []
