# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from collections import Counter
from unittest import mock

import pytest
from tornado.testing import gen_test

from tests.base import assert_is_jpeg, assert_is_webp
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, RequestParameters, ServerParameters
from thumbor.handlers import BaseHandler
from thumbor.importer import Importer
from thumbor.loaders import file_loader
from thumbor.result_storages.file_storage import Storage as FileResultStorage

NEGOTIATION_OPTIONS = frozenset(
    (
        "AUTO_IMAGE_FORMAT_PREFERENCE",
        "AUTO_WEBP",
        "AUTO_AVIF",
        "AUTO_JPG",
        "AUTO_HEIF",
        "AUTO_PNG",
        "AUTO_PNG_TO_JPG",
    )
)
ACCEPTS_WEBP = {"Accept": "image/webp,*/*;q=0.8"}
ACCEPTS_JPEG = {"Accept": "image/jpeg"}
FILE_RESULT_STORAGE = "thumbor.result_storages.file_storage"
RESULT_STORAGE_BY_THE_DOCUMENTED_HELPER = (
    "tests.fixtures.result_storage_by_the_documented_helper"
)
URL = "/unsafe/40x40/image.jpg"
QUESTIONS_OF_THE_NEGOTIATION = [
    ("AUTO_WEBP", "can_auto_convert_to_webp"),
    ("AUTO_AVIF", "can_auto_convert_to_avif"),
    ("AUTO_JPG", "can_auto_convert_to_jpg"),
    ("AUTO_HEIF", "can_auto_convert_to_heif"),
    ("AUTO_PNG", "can_auto_convert_to_png"),
    ("AUTO_PNG_TO_JPG", "can_auto_convert_png_to_jpg"),
]


def counting_config(reads, **settings):
    class CountingConfig(Config):
        def __getattribute__(self, name):
            if name in NEGOTIATION_OPTIONS:
                reads[name] += 1

            return super().__getattribute__(name)

    return CountingConfig(**settings)


def context_with_result_storage(
    test_case, config, result_storage=FILE_RESULT_STORAGE
):
    config.SECURITY_KEY = "ACME-SEC"
    config.LOADER = "thumbor.loaders.file_loader"
    config.FILE_LOADER_ROOT_PATH = test_case.loader_path
    config.STORAGE = "thumbor.storages.no_storage"
    config.RESULT_STORAGE = result_storage
    config.RESULT_STORAGE_STORES_UNSAFE = True
    config.RESULT_STORAGE_FILE_STORAGE_ROOT_PATH = test_case.root_path

    importer = Importer(config)
    importer.import_modules()
    server = ServerParameters(
        8889, "localhost", "thumbor.conf", None, "info", None
    )
    server.security_key = "ACME-SEC"
    return Context(server, config, importer)


class NegotiationReadsTestCase(BaseImagingTestCase):
    settings = {}

    def get_context(self):
        self.reads = Counter()
        return context_with_result_storage(
            self, counting_config(self.reads, **self.settings)
        )

    async def get_as_webp(self):
        self.reads.clear()
        return await self.async_fetch(URL, headers=ACCEPTS_WEBP)

    @gen_test
    async def test_stored_result_reads_no_option_twice(self):
        with mock.patch.object(
            file_loader, "load", wraps=file_loader.load
        ) as load:
            await self.get_as_webp()
            response = await self.get_as_webp()

        assert response.code == 200
        assert load.call_count == 1
        assert max(self.reads.values()) == 1

    @gen_test
    async def test_new_result_reads_the_preference_once(self):
        response = await self.get_as_webp()

        assert response.code == 200
        assert self.reads["AUTO_IMAGE_FORMAT_PREFERENCE"] == 1


class NegotiationReadsWithAutoWebPTestCase(NegotiationReadsTestCase):
    settings = {"AUTO_WEBP": True}


class NegotiationReadsWithPreferenceTestCase(NegotiationReadsTestCase):
    settings = {"AUTO_IMAGE_FORMAT_PREFERENCE": ["avif", "webp"]}


class ConfigurationChangedBetweenRequestsTestCase(BaseImagingTestCase):
    def get_context(self):
        return context_with_result_storage(self, Config())

    @gen_test
    async def test_next_request_follows_the_configuration(self):
        before = await self.async_fetch(URL, headers=ACCEPTS_WEBP)
        self.context.config.AUTO_WEBP = True
        after = await self.async_fetch(URL, headers=ACCEPTS_WEBP)

        assert_is_jpeg(before.body)
        assert "Vary" not in before.headers
        assert_is_webp(after.body)
        assert after.headers["Vary"] == "Accept"


class ConfigurationChangedDuringARequestTestCase(BaseImagingTestCase):
    def get_context(self):
        return context_with_result_storage(self, Config())

    async def get_while_webp_is_turned_on(self):
        config = self.context.config
        load = file_loader.load

        async def load_and_turn_webp_on(context, path):
            config.AUTO_WEBP = True
            return await load(context, path)

        with mock.patch.object(file_loader, "load", load_and_turn_webp_on):
            return await self.async_fetch(URL, headers=ACCEPTS_WEBP)

    @gen_test
    async def test_request_keeps_the_configuration_it_started_with(self):
        during = await self.get_while_webp_is_turned_on()

        assert_is_jpeg(during.body)
        assert "Vary" not in during.headers

    @gen_test
    async def test_stored_result_is_the_one_of_its_place(self):
        await self.get_while_webp_is_turned_on()
        without_webp = await self.async_fetch(URL, headers=ACCEPTS_JPEG)
        with_webp = await self.async_fetch(URL, headers=ACCEPTS_WEBP)

        assert_is_jpeg(without_webp.body)
        assert_is_webp(with_webp.body)


class ConfigurationChangedUnderAnotherResultStorageTestCase(
    ConfigurationChangedDuringARequestTestCase
):
    def get_context(self):
        return context_with_result_storage(
            self, Config(), RESULT_STORAGE_BY_THE_DOCUMENTED_HELPER
        )


def handler_of_a_request(config, handler_class=BaseHandler):
    engine = mock.Mock()
    engine.is_multiple.return_value = False
    engine.has_transparency.return_value = False
    handler = object.__new__(handler_class)
    handler.context = Context(config=config)
    handler.context.request = RequestParameters(
        accepts_webp=True,
        accepts_avif=True,
        accepts_heif=True,
        accepts_png=True,
        accepts_jpeg=True,
    )
    handler.context.request.engine = engine
    return handler


@pytest.mark.parametrize("option, question", QUESTIONS_OF_THE_NEGOTIATION)
def test_request_keeps_the_options_it_started_with(option, question):
    config = Config()
    handler = handler_of_a_request(config)
    before = getattr(handler, question)()
    setattr(config, option, True)

    assert not before
    assert not getattr(handler, question)()


@pytest.mark.parametrize("option, question", QUESTIONS_OF_THE_NEGOTIATION)
def test_next_request_follows_the_option(option, question):
    config = Config()
    getattr(handler_of_a_request(config), question)()
    setattr(config, option, True)

    assert getattr(handler_of_a_request(config), question)()


@pytest.mark.parametrize("option, question", QUESTIONS_OF_THE_NEGOTIATION)
def test_question_is_answered_by_its_option_beside_a_preference(
    option, question
):
    preference = ["webp", "avif", "jpg", "heif", "png"]
    off = Config(AUTO_IMAGE_FORMAT_PREFERENCE=preference)
    on = Config(AUTO_IMAGE_FORMAT_PREFERENCE=preference, **{option: True})

    assert not getattr(handler_of_a_request(off), question)()
    assert getattr(handler_of_a_request(on), question)()


def test_is_webp_answers_by_the_options_the_request_read():
    config = Config()
    handler = handler_of_a_request(config)
    before = handler.can_auto_convert_to_webp()
    config.AUTO_WEBP = True

    assert not before
    assert not handler.is_webp(handler.context)


def test_is_webp_is_off_beside_another_automatic_format():
    handler = handler_of_a_request(Config(AUTO_AVIF=True, AUTO_PNG=True))

    assert not handler.can_auto_convert_to_webp()


def test_is_webp_answers_by_the_request_of_the_context_it_is_given():
    handler = handler_of_a_request(Config(AUTO_WEBP=True))
    another = handler_of_a_request(Config(AUTO_WEBP=True)).context
    another.request.accepts_webp = False

    assert handler.can_auto_convert_to_webp()
    assert not handler.is_webp(another)


def test_is_webp_answers_by_the_context_it_is_given():
    handler = handler_of_a_request(Config())
    another = handler_of_a_request(Config(AUTO_WEBP=True)).context

    assert not handler.can_auto_convert_to_webp()
    assert handler.is_webp(another)


def test_is_webp_answers_by_the_options_the_given_context_read():
    config = Config(AUTO_WEBP=True)
    another = handler_of_a_request(config)
    before = another.can_auto_convert_to_webp()
    config.AUTO_WEBP = False
    handler = handler_of_a_request(Config())

    assert before
    assert handler.is_webp(another.context)


def test_is_webp_reads_another_configuration_its_context_is_given():
    handler = handler_of_a_request(Config(AUTO_WEBP=True))
    before = handler.can_auto_convert_to_webp()
    handler.context.config = Config()

    assert before
    assert not handler.is_webp(handler.context)


def test_is_webp_that_asks_the_base_class_keeps_the_options_of_the_request():
    class Handler(BaseHandler):
        webp_is_allowed = True

        def is_webp(self, context):
            return self.webp_is_allowed and super().is_webp(context)

    config = Config()
    handler = handler_of_a_request(config, Handler)
    before = handler.can_auto_convert_to_webp()
    config.AUTO_WEBP = True

    assert not before
    assert not handler.can_auto_convert_to_webp()


def test_is_webp_put_on_a_handler_is_asked():
    handler = handler_of_a_request(Config())
    handler.is_webp = lambda context: True

    assert handler.can_auto_convert_to_webp()


def test_is_webp_put_on_the_base_class_is_asked():
    handler = handler_of_a_request(Config())

    with mock.patch.object(BaseHandler, "is_webp", return_value=True):
        assert handler.can_auto_convert_to_webp()


def test_file_result_storage_keeps_the_options_the_request_read():
    config = Config(RESULT_STORAGE_FILE_STORAGE_ROOT_PATH="/results")
    context = Context(config=config)
    context.request = RequestParameters(accepts_webp=True)
    storage = FileResultStorage(context)
    before = storage.normalize_path(URL)
    config.AUTO_WEBP = True

    assert not storage.is_auto_webp
    assert storage.normalize_path(URL) == before
    assert storage.normalize_path_legacy(URL) == f"/results/v2/un/sa{URL}"


class PngToJpgBesideAutoPngTestCase(BaseImagingTestCase):
    def get_context(self):
        return context_with_result_storage(
            self, Config(AUTO_PNG_TO_JPG=True, AUTO_PNG=True)
        )

    @gen_test
    async def test_flags_are_not_taken_for_a_preference(self):
        response = await self.async_fetch(
            "/unsafe/Giunchedi%2C_Filippo_January_2015_01.png",
            headers={"Accept": "image/png"},
        )

        assert_is_jpeg(response.body)
