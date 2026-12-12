from . import ClaudeAssistant


def getMetaData():
    return {}


def register(app):
    return {"extension": ClaudeAssistant.ClaudeAssistant()}
