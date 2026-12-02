"""ModelType admin: inline images on an unsaved ModelType, and the 2-image limit."""
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from dashboard.models import ModelImage, ModelType, Vendor

MEDIA = tempfile.mkdtemp(prefix="voltrack_test_media_")

# Forcing local filesystem storage here, not just MEDIA_ROOT: settings.py
# switches the *default* storage to S3 (voltrack.storage_backends.MediaStorage)
# whenever AWS_STATIC_BUCKET_NAME is set in the environment -- true for anyone
# whose .env mirrors the deployed config. Without this override, a real AWS
# account would see this test upload live images to the real S3 bucket on
# every run instead of to MEDIA_ROOT, and fail outright wherever the bucket
# isn't reachable (e.g. no AWS credentials in CI).
_LOCAL_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


def _png(name):
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=_LOCAL_STORAGES)
class ModelImageLimitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vendor = Vendor.objects.create(vendor_name="V1")
        cls.admin = get_user_model().objects.create_superuser("adm", "a@example.com", "pw")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def _post(self, n_images, model_number):
        data = {
            "vendor": self.vendor.pk,
            "model_number": model_number,
            "category": "bus",
            "images-TOTAL_FORMS": str(n_images),
            "images-INITIAL_FORMS": "0",
            "images-MIN_NUM_FORMS": "0",
            "images-MAX_NUM_FORMS": "2",
            "specification-TOTAL_FORMS": "0",
            "specification-INITIAL_FORMS": "0",
            "specification-MIN_NUM_FORMS": "0",
            "specification-MAX_NUM_FORMS": "1",
        }
        for i in range(n_images):
            data[f"images-{i}-image"] = _png(f"i{i}.png")
        return data

    def setUp(self):
        self.client.force_login(self.admin)

    def test_add_with_images_on_unsaved_model_type_does_not_500(self):
        # Regression: the inline image's clean() used model_type.images on an unsaved parent.
        resp = self.client.post(reverse("admin:dashboard_modeltype_add"), self._post(2, "M-1"))
        self.assertEqual(resp.status_code, 302)
        mt = ModelType.objects.get(model_number="M-1")
        self.assertEqual(mt.images.count(), 2)

    def test_server_rejects_a_third_image_on_a_new_model_type(self):
        resp = self.client.post(reverse("admin:dashboard_modeltype_add"), self._post(3, "M-2"))
        self.assertEqual(resp.status_code, 200)  # form re-shown with errors
        self.assertFalse(ModelType.objects.filter(model_number="M-2").exists())

    def test_model_clean_limits_existing_model_type_to_two(self):
        mt = ModelType.objects.create(vendor=self.vendor, model_number="M-3", category="bus")
        ModelImage.objects.create(model_type=mt, image="vehicles/a.png")
        ModelImage.objects.create(model_type=mt, image="vehicles/b.png")
        with self.assertRaises(ValidationError):
            ModelImage(model_type=mt, image="vehicles/c.png").clean()
        # editing an existing image is still allowed
        ModelImage.objects.get(image="vehicles/a.png").clean()
