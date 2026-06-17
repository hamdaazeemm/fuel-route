from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start_lng = serializers.FloatField()
    start_lat = serializers.FloatField()
    finish_lng = serializers.FloatField()
    finish_lat = serializers.FloatField()
    # Configurable vehicle parameters (optional)
    mpg = serializers.FloatField(required=False, default=10.0)
    range_miles = serializers.IntegerField(required=False, default=500)

    def validate(self, data):
        # Basic US bounds check
        for lat_field in ['start_lat', 'finish_lat']:
            if not (24.0 <= data[lat_field] <= 49.5):
                raise serializers.ValidationError(f"{lat_field} is outside the US.")
        for lng_field in ['start_lng', 'finish_lng']:
            if not (-125.0 <= data[lng_field] <= -66.0):
                raise serializers.ValidationError(f"{lng_field} is outside the US.")

        # Vehicle params validation
        mpg = data.get('mpg', 10.0)
        range_miles = data.get('range_miles', 500)
        if mpg <= 0 or mpg > 200:
            raise serializers.ValidationError('`mpg` must be a positive number and reasonably bounded.')
        if range_miles <= 0 or range_miles > 2000:
            raise serializers.ValidationError('`range_miles` must be a positive integer and reasonably bounded.')

        return data