"""acceleo_agent's own HTTP routes, split by concern the same way
cicd_platform_builder/routes/ already is: main.py registers each router,
never grows its own endpoint bodies as this service gains more real HTTP
surface.
"""
