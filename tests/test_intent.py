"""Driver intent router — commands never go through GPT for the decision."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.communication.intent import Command, IntentKind, parse_intent


class TestCommands:
    def test_box(self):
        i = parse_intent("Box this lap")
        assert i.kind == IntentKind.COMMAND
        assert i.command == Command.BOX

    def test_pit_synonym(self):
        i = parse_intent("I'm pitting")
        assert i.command == Command.BOX

    def test_stay_out(self):
        i = parse_intent("Stay out")
        assert i.command == Command.STAY_OUT

    def test_no_box(self):
        i = parse_intent("Don't box")
        assert i.command == Command.STAY_OUT

    def test_push(self):
        assert parse_intent("Push").command == Command.PUSH

    def test_save_tyres(self):
        assert parse_intent("Save the tyres").command == Command.CONSERVE

    def test_fuel_save(self):
        assert parse_intent("Fuel save").command == Command.FUEL_SAVE

    def test_defend(self):
        assert parse_intent("Defend").command == Command.DEFEND

    def test_attack(self):
        assert parse_intent("Attack").command == Command.ATTACK

    def test_harvest(self):
        assert parse_intent("Harvest").command == Command.HARVEST

    def test_charge_battery(self):
        assert parse_intent("Charge the battery").command == Command.HARVEST

    def test_deploy(self):
        assert parse_intent("Deploy").command == Command.DEPLOY

    def test_should_i_harvest_is_question(self):
        i = parse_intent("Should I harvest?")
        assert i.kind == IntentKind.QUESTION



class TestQuestions:
    def test_should_i_box_is_question_not_command(self):
        i = parse_intent("Should I box?")
        assert i.kind == IntentKind.QUESTION
        assert i.command is None

    def test_how_are_the_rears(self):
        i = parse_intent("How are the rears?")
        assert i.kind == IntentKind.QUESTION

    def test_whats_the_gap(self):
        i = parse_intent("What's the gap")
        assert i.kind == IntentKind.QUESTION

    def test_can_i_make_the_end(self):
        i = parse_intent("Can I make the end?")
        assert i.kind == IntentKind.QUESTION

    def test_status_is_question(self):
        i = parse_intent("Status")
        assert i.kind == IntentKind.QUESTION
        assert i.command == Command.STATUS


class TestRadio:
    def test_empty_is_radio(self):
        i = parse_intent("")
        assert i.kind == IntentKind.RADIO

    def test_copy_that(self):
        i = parse_intent("Copy that")
        assert i.kind == IntentKind.RADIO
