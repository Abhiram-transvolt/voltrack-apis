from django.test import TestCase

from vehicle.forms import RiskAssessmentForm


class PduHazardTests(TestCase):
    def test_pdu_is_a_hazard_type_option(self):
        form = RiskAssessmentForm(prefix='risk')
        options = dict(form.fields['hazard_type'].choices)
        self.assertEqual(options['pdu'], 'PDU (Power Distribution Unit)')
        self.assertIn('PDU (Power Distribution Unit)', form['hazard_type'].as_widget())

    def test_it_sits_before_external_factor_which_stays_last(self):
        values = [v for v, _ in RiskAssessmentForm(prefix='risk').fields['hazard_type'].choices]
        self.assertEqual(values[-2:], ['pdu', 'external_factor'])

    def test_a_risk_assessment_can_be_saved_with_it(self):
        form = RiskAssessmentForm({
            'risk-hazard_type': 'pdu', 'risk-hazard_scope': 'vehicle',
            'risk-likelihood': 3, 'risk-severity': 3, 'risk-detectability': 3,
        }, prefix='risk')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['hazard_type'], 'pdu')
