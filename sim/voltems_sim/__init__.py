"""Simulator backend for voltems.pl/symulator (D-148).

Runs in the browser (Pyodide) on the integration's pure modules: the same price, forecast, planner
and schedule code as in Home Assistant, fed with simulated inputs instead of an inverter. It never
does I/O: the page fetches PSE and Open-Meteo data and passes the raw JSON in.
"""
