"""Reglas del conector sin acceso a la base de datos.

Toda condición, cálculo o validación vive aquí; los controladores y hooks solo traen
los datos, llaman a estas funciones y guardan el resultado. Las funciones de validación
devuelven el texto del error, o None si no hay error.
"""
