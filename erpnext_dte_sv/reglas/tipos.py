"""El módulo de reglas de cada tipo de DTE que el conector emite. Todos tienen FIJOS, calcular(d), armar(d) y
error_cliente(v)."""

from erpnext_dte_sv.reglas import ccf, fe, notas
from erpnext_dte_sv.reglas.configuracion import CREDITO_FISCAL, FACTURA, NOTA_CREDITO

REGLAS = {FACTURA: fe, CREDITO_FISCAL: ccf, NOTA_CREDITO: notas}
