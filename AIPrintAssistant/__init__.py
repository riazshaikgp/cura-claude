from . import AIPrintAssistant


def getMetaData():
    return {}


def register(app):
    return {"extension": AIPrintAssistant.AIPrintAssistant()}
