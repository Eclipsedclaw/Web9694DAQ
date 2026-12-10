"""The XIAOLAB DAQ web server: one shared server on the DAQ computer, opened in a browser through ssh -L port forwarding.

    settings.py   server settings and where its files are
    accounts.py   accounts (roles, passwords) and sign-ins
    station.py    the DAQ station: the configuration, the run, ROOT conversion, tools, link checks, data files
    server.py     the web layer (aiohttp): pages, the JSON interface, live events, who may do what
    wrapper.py    runs testDAQ apart from the server, so a run goes on when the server restarts
    cli.py        python -m xiaolab_daq_gui.web serve | user ...
"""
