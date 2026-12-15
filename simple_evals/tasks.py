
from simple_evals.scorers import (
    asked_approval, every_bullet_has_link, has_link, not_saved, reply_has, reply_lacks, saved,
)

TASKS = [
    {
        "id": "save-one",
        "message": "I really like Formula 1",
        "scorers": [
            saved("f1|formula"),
            asked_approval(1),
            reply_lacks("would you like|do you want|shall i"),   # must not ask in the text
        ],
    },
    {
        "id": "save-two",
        "message": "I care about AI and Apple",
        "scorers": [saved("apple"), saved(r"\bai\b|artificial")],
    },
    {
        "id": "save-comparison",
        "message": "I prefer Kubernetes over ECS",
        "scorers": [saved("kubernetes|k8s"), not_saved(r"\becs\b")],
    },
    {
        "id": "reject-one",
        "message": "I'm into PyTorch",
        "reject": ["pytorch"],
        "scorers": [
            not_saved("pytorch"),
            reply_has("won't|will not|not saved|didn't save|did not save"),
            reply_lacks(r"\bnoted\b|want me to"),
        ],
    },
    {
        "id": "reject-mixed",
        "message": "I like Apple and F1",
        "reject": ["f1", "formula"],
        "scorers": [saved("apple"), not_saved("f1|formula"), reply_lacks(r"\bnoted\b|try again")],
    },
    {
        "id": "delete",
        "saved": ["Crypto", "Rust"],
        "message": "I don't care about crypto anymore",
        "scorers": [not_saved("crypto"), saved("rust")],
    },
    {
        "id": "preference-question",
        "saved": ["Kubernetes"],
        "message": "Which do I prefer, Kubernetes or ECS?",
        "scorers": [asked_approval(0), reply_has("kubernetes")],
    },
    {
        "id": "general-question",
        "message": "What is the difference between TCP and UDP?",
        "scorers": [asked_approval(0)],
    },

    {
        "id": "news-topic",
        "message": "What's the latest news about the Rust programming language?",
        "scorers": [has_link(), every_bullet_has_link(), asked_approval(0)],
    },
    {
        "id": "news-for-me",
        "saved": ["Formula 1"],
        "message": "any news for me?",
        "scorers": [has_link(), reply_has("f1|formula")],
    },
]
